"""Core application orchestration."""

import re
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from .import_monitor import ImportMonitor
from .llm import LLM
from .self_model import SelfModel
from .vault import Vault


class Brain:
    """Coordinate LLM calls, vault storage, and interactive workflow."""

    def __init__(self, llm: LLM, vault: Vault, self_model: SelfModel, import_monitor: ImportMonitor):
        self.llm = llm
        self.vault = vault
        self.self_model = self_model
        self.import_monitor = import_monitor

        self.conversation_history: List[Dict[str, str]] = []
        self.current_mode = "normal"  # normal, branch, single_note
        self.current_branch: Optional[str] = None
        self.current_note: Optional[str] = None

    def add_to_conversation(self, role: str, content: str):
        """Append a message to the in-memory conversation history."""
        self.conversation_history.append({"role": role, "content": content})

    def clear_conversation(self):
        """Clear the in-memory conversation history."""
        self.conversation_history = []

    def import_files(self) -> List[Dict]:
        """Scan inbox files and return pending import items."""
        pending_files = self.import_monitor.list_pending_files()
        return [
            {
                "file_path": file_path,
                "filename": file_path.name,
                "status": "pending",
                "draft": None,
            }
            for file_path in pending_files
        ]

    def extract_file_content(self, file_path: Path) -> List[Dict]:
        """Extract one or more structured drafts from an inbox file."""
        content = self.import_monitor.get_file_content(file_path)
        extracted = self.llm.extract_content(content, content_type="document")
        extracted_list = extracted if isinstance(extracted, list) else [extracted]
        drafts = []
        for item in extracted_list:
            drafts.append(
                {
                    "filename": item["filename"],
                    "keywords": item["keywords"],
                    "summary": item["summary"],
                    "content": item["content"],
                    "source_filename": file_path.name,
                }
            )
        return drafts

    def confirm_import(self, file_path: Path, draft: Dict, source_filename: Optional[str] = None) -> Optional[str]:
        """Move the source file and save the confirmed note into orphans."""
        try:
            if source_filename:
                resolved_source = source_filename
            else:
                source_path = self.import_monitor.move_to_sources(file_path, self.vault.sources_path)
                resolved_source = source_path.name
            self.vault.create_note_file(
                filename=draft["filename"],
                source=resolved_source,
                keywords=draft["keywords"],
                summary=draft.get("summary", ""),
                content=draft["content"],
                location="orphans",
            )
            self.vault.rebuild_derived_files()
            return resolved_source
        except Exception as exc:
            print(f"导入失败: {exc}")
            return None

    def chat(self, user_input: str) -> str:
        """Continue the current chat session."""
        messages = [*self.conversation_history, {"role": "user", "content": user_input}]
        response = self.llm.chat(messages, temperature=0.7)
        self.add_to_conversation("user", user_input)
        self.add_to_conversation("assistant", response)
        return response

    def save_conversation(self) -> Optional[Dict]:
        """Extract the current conversation into a save draft."""
        conversation_messages = [
            message
            for message in self.conversation_history
            if message["role"] in {"user", "assistant"} and message["content"].strip()
        ]

        if not conversation_messages:
            return None

        conversation_text = "\n\n".join(
            f"[{message['role']}]: {message['content']}" for message in conversation_messages
        )
        extracted = self.llm.extract_content(conversation_text, content_type="conversation")
        source_filename = f"conversation_{datetime.now().strftime('%Y%m%d_%H%M%S')}.md"

        return {
            "filename": extracted["filename"],
            "keywords": extracted["keywords"],
            "summary": extracted["summary"],
            "content": extracted["content"],
            "source_filename": source_filename,
            "conversation_text": conversation_text,
        }

    def confirm_save(self, draft: Dict) -> bool:
        """Persist the confirmed conversation note and refresh derived state."""
        try:
            source_path = self.vault.sources_path / draft["source_filename"]
            source_path.write_text(draft["conversation_text"], encoding="utf-8")

            if self.current_mode == "branch" and self.current_branch:
                location = self.current_branch
            else:
                location = "orphans"

            self.vault.create_note_file(
                filename=draft["filename"],
                source=draft["source_filename"],
                keywords=draft["keywords"],
                summary=draft.get("summary", ""),
                content=draft["content"],
                location=location,
            )

            if location != "orphans":
                self._rebuild_branch_summary(location)

            self.vault.rebuild_derived_files()
            self.self_model.update_from_conversation(draft["conversation_text"])
            self.clear_conversation()
            return True
        except Exception as exc:
            print(f"保存失败: {exc}")
            return False

    def put_forever_memory(self, content: str):
        """Append content to forever memory."""
        self.vault.append_forever_memory(content)

    def get_from_forever_memory(self, question: str) -> str:
        """Answer a question using forever memory only."""
        memory_content = self.vault.read_forever_memory()
        if not memory_content.strip():
            return "永久记忆区为空。"
        return self.llm.answer_with_memory(question, memory_content)

    def list_branches_and_orphans(self) -> Dict:
        """Return branch and orphan listings for the /branches view."""
        state = self.vault.read_state()
        result = {
            "branches": [],
            "orphans": [],
            "should_upgrade": state.orphans_count >= state.upgrade_threshold,
        }

        for branch_entry in state.branch_entries:
            result["branches"].append(
                {
                    "name": branch_entry["name"],
                    "summary": branch_entry.get("summary", ""),
                    "note_count": len(branch_entry.get("note_files", [])),
                }
            )

        for orphan_file in state.orphan_note_files:
            note_path = self.vault.orphans_path / orphan_file
            note = self.vault.read_note_file(note_path)
            if note:
                result["orphans"].append(
                    {
                        "filename": orphan_file,
                        "keywords": note.keywords,
                        "summary": note.summary or (note.content[:100] + "..." if len(note.content) > 100 else note.content),
                    }
                )

        return result

    def enter_branch(self, branch_name: str):
        """Enter branch mode."""
        self.current_mode = "branch"
        self.current_branch = branch_name
        self.current_note = None
        self.clear_conversation()

        msg_path = self.vault.branches_path / branch_name / "msg.json"
        if msg_path.exists():
            msg_content = msg_path.read_text(encoding="utf-8")
            self.add_to_conversation(
                "system",
                "你现在进入了一个知识分支。以下 msg.json 仅作为对话背景，不是硬约束。\n\n"
                f"{msg_content}",
            )

    def enter_single_note(self, note_filename: str):
        """Enter single-note mode using an orphan note."""
        self.current_mode = "single_note"
        self.current_note = note_filename
        self.current_branch = None
        self.clear_conversation()

        note_path = self.vault.orphans_path / note_filename
        if note_path.exists():
            note_content = note_path.read_text(encoding="utf-8")
            self.add_to_conversation(
                "system",
                "你现在进入了一条知识笔记。以下内容仅作为当前对话背景。\n\n"
                f"{note_content}",
            )

    def exit_mode(self):
        """Return to normal mode."""
        self.current_mode = "normal"
        self.current_branch = None
        self.current_note = None
        self.clear_conversation()

    def search(self, query: str) -> str:
        """Search knowledge depending on the current mode."""
        if self.current_mode == "branch" and self.current_branch:
            return self._search_in_branch(query, self.current_branch)
        if self.current_mode == "single_note" and self.current_note:
            return self._search_in_note(query, self.current_note)
        return self._search_global(query)

    def _search_in_branch(self, query: str, branch_name: str) -> str:
        """Search inside the current branch."""
        msg = self.vault.read_branch_msg(branch_name)
        note_files = self.vault.list_branch_notes(branch_name)
        sources = []

        context_parts = [f"分支: {branch_name}"]
        if msg and msg.summary:
            context_parts.append(f"摘要: {msg.summary}")

        selected_files = self._select_branch_note_files(query, note_files, limit=5)
        for note_file in selected_files:
            note_path = self.vault.branches_path / branch_name / note_file
            note = self.vault.read_note_file(note_path)
            if note:
                context_parts.append(f"\n## {note.filename}\n{note.content}")
                if note.source:
                    sources.append(note.source)

        if not sources and msg:
            sources.extend(msg.source_files)

        context = "\n".join(context_parts)
        answer = self.llm.answer_with_branch_context(query, context)
        return self._append_sources(answer, sources)

    def _search_in_note(self, query: str, note_filename: str) -> str:
        """Search inside a single orphan note."""
        note_path = self.vault.orphans_path / note_filename
        note = self.vault.read_note_file(note_path)
        if not note:
            return "笔记读取失败。"

        context = f"# {note.filename}\n\n{note.content}"
        answer = self.llm.answer_with_branch_context(query, context)
        return self._append_sources(answer, [note.source] if note.source else [])

    def _search_global(self, query: str) -> str:
        """Search the whole knowledge base using state.json candidates first."""
        state = self.vault.read_state()
        candidates = []

        for branch_entry in state.branch_entries:
            candidates.append(
                {
                    "name": branch_entry["name"],
                    "summary": branch_entry.get("summary", ""),
                    "note_files": branch_entry.get("note_files", []),
                    "type": "branch",
                }
            )

        for orphan_file in state.orphan_note_files:
            note_path = self.vault.orphans_path / orphan_file
            note = self.vault.read_note_file(note_path)
            if note:
                candidates.append(
                    {
                        "name": orphan_file,
                        "summary": note.summary or note.content[:100],
                        "note_files": [],
                        "type": "orphan",
                    }
                )

        if not candidates:
            return "知识库为空。"

        relevant_names = self.llm.search_relevant_content(query, candidates)
        if not relevant_names:
            return "未找到相关内容。"

        context_parts = []
        sources = []
        for name in relevant_names:
            candidate = next((item for item in candidates if item["name"] == name), None)
            if not candidate:
                continue

            if candidate["type"] == "branch":
                branch_name = candidate["name"]
                msg = self.vault.read_branch_msg(branch_name)
                summary = msg.summary if msg else candidate.get("summary", "")
                context_parts.append(f"## 分支: {branch_name}\n{summary}".strip())
                candidate_sources = []

                note_files = candidate.get("note_files", [])
                for note_file in self._select_branch_note_files(query, note_files, limit=3):
                    note_path = self.vault.branches_path / branch_name / note_file
                    note = self.vault.read_note_file(note_path)
                    if note:
                        context_parts.append(f"\n### {note.filename}\n{note.content[:400]}")
                        if note.source:
                            candidate_sources.append(note.source)
                if msg and not candidate_sources:
                    candidate_sources.extend(msg.source_files)
                sources.extend(candidate_sources)
            else:
                note_path = self.vault.orphans_path / name
                note = self.vault.read_note_file(note_path)
                if note:
                    context_parts.append(f"## {note.filename}\n{note.content}")
                    if note.source:
                        sources.append(note.source)

        if not context_parts:
            return "未找到相关内容。"

        context = "\n\n".join(context_parts)
        answer = self.llm.answer_with_branch_context(query, context)
        return self._append_sources(answer, sources)

    def _select_branch_note_files(self, query: str, note_files: List[str], limit: int = 3) -> List[str]:
        """Select the most likely note files inside a branch for a query."""
        if not note_files:
            return []

        query_lower = query.lower()
        query_tokens = [token for token in re.split(r"\s+", query_lower) if token]
        scored = []

        for note_file in note_files:
            note_name = note_file.lower().removesuffix(".md")
            score = 0
            if note_name == query_lower or note_file.lower() == query_lower:
                score += 100
            if query_lower and query_lower in note_name:
                score += 50
            score += sum(5 for token in query_tokens if token and token in note_name)
            scored.append((score, note_file))

        scored.sort(key=lambda item: (-item[0], item[1]))
        selected = [note_file for score, note_file in scored if score > 0][:limit]
        if selected:
            return selected
        return note_files[:limit]

    def regenerate_draft(
        self,
        original_content: str,
        draft: Dict,
        content_type: str = "document",
        fields: Optional[List[str]] = None,
        instruction: str = "",
    ) -> Dict:
        """Regenerate one draft with optional constraints."""
        regenerated = self.llm.regenerate_draft(
            original_content=original_content,
            current_draft=draft,
            content_type=content_type,
            fields=fields,
            instruction=instruction,
        )
        updated = dict(draft)
        updated.update(regenerated)
        return updated

    def _append_sources(self, answer: str, sources: List[str]) -> str:
        """Append source filenames to a search answer."""
        unique_sources = sorted({source for source in sources if source})
        if not unique_sources:
            return answer
        return f"{answer}\n\n来源: {', '.join(unique_sources)}"

    def source_query(self, query: str) -> str:
        """Return source filenames for matching branches or notes."""
        state = self.vault.read_state()
        query_lower = query.lower().strip()

        candidates = []
        for branch_entry in state.branch_entries:
            candidates.append(
                {
                    "name": branch_entry["name"],
                    "display_name": branch_entry["name"],
                    "type": "branch",
                    "branch": branch_entry["name"],
                }
            )

        for orphan_file in state.orphan_note_files:
            candidates.append(
                {
                    "name": orphan_file,
                    "display_name": orphan_file,
                    "type": "orphan",
                    "branch": None,
                }
            )

        for branch_entry in state.branch_entries:
            branch_name = branch_entry["name"]
            for note_file in branch_entry.get("note_files", []):
                candidates.append(
                    {
                        "name": note_file,
                        "display_name": f"{branch_name}/{note_file}",
                        "type": "branch_note",
                        "branch": branch_name,
                    }
                )

        matched = []
        for candidate in candidates:
            score = self._match_score(query_lower, candidate["name"].lower())
            if score is not None:
                matched.append((score, candidate))

        if not matched:
            return "未找到匹配项。"

        matched.sort(key=lambda item: (item[0], item[1]["display_name"]))
        results = []
        seen = set()

        for _, item in matched:
            display_name = item["display_name"]
            if display_name in seen:
                continue
            seen.add(display_name)

            if item["type"] == "branch":
                msg = self.vault.read_branch_msg(item["branch"])
                if msg and msg.source_files:
                    sources = sorted(set(msg.source_files))
                else:
                    sources = []
                    for note_file in self.vault.list_branch_notes(item["branch"]):
                        note_path = self.vault.branches_path / item["branch"] / note_file
                        source = self.vault.read_note_source(note_path)
                        if source:
                            sources.append(source)
                    sources = sorted(set(sources))
                if sources:
                    results.append(f"分支 [{display_name}] 来源: {', '.join(sources)}")
            elif item["type"] == "orphan":
                note_path = self.vault.orphans_path / item["name"]
                source = self.vault.read_note_source(note_path)
                if source:
                    results.append(f"笔记 [{display_name}] 来源: {source}")
            else:
                note_path = self.vault.branches_path / item["branch"] / item["name"]
                source = self.vault.read_note_source(note_path)
                if source:
                    results.append(f"笔记 [{display_name}] 来源: {source}")

            if len(results) >= 5:
                break

        return "\n".join(results) if results else "未找到来源信息。"

    def _match_score(self, query_lower: str, candidate_name: str) -> Optional[int]:
        """Return a sortable match score, or None when there is no match."""
        normalized_candidate = candidate_name.removesuffix(".md")
        normalized_query = query_lower.removesuffix(".md")

        if normalized_candidate == normalized_query:
            return 0
        if normalized_query and normalized_query in normalized_candidate:
            return 1

        query_tokens = [token for token in re.split(r"\s+", normalized_query) if token]
        if query_tokens and all(token in normalized_candidate for token in query_tokens):
            return 2
        return None

    def upgrade_knowledge_base(self) -> Optional[Dict]:
        """Generate a re-upgrade plan from orphan notes and branch summaries."""
        orphans_info = []
        for orphan_file in self.vault.list_orphans():
            orphan_path = self.vault.orphans_path / orphan_file
            note = self.vault.read_note_file(orphan_path)
            if note:
                orphans_info.append(
                    {
                        "filename": orphan_file,
                        "summary": note.content[:200],
                        "keywords": note.keywords,
                        "source": note.source,
                    }
                )

        branches_info = []
        for branch_name in self.vault.list_branches():
            msg = self.vault.read_branch_msg(branch_name)
            note_files = self.vault.list_branch_notes(branch_name)
            branches_info.append(
                {
                    "name": branch_name,
                    "summary": msg.summary if msg else "",
                    "keywords": msg.keywords if msg else [],
                    "note_files": note_files,
                    "note_count": len(note_files),
                }
            )

        return self.llm.generate_branch_plan(orphans_info, branches_info)

    def execute_upgrade_plan(self, plan: Dict) -> bool:
        """Execute the confirmed upgrade plan."""
        try:
            for action in plan.get("actions", []):
                self._execute_action(action)

            self._remove_empty_branches()

            for branch_name in self.vault.list_branches():
                self._rebuild_branch_summary(branch_name)

            self.vault.rebuild_derived_files(last_upgrade_at=datetime.now().isoformat())
            return True
        except Exception as exc:
            print(f"执行整理计划失败: {exc}")
            return False

    def _execute_action(self, action: str):
        """Execute one upgrade action."""
        if action.startswith("CREATE_BRANCH:"):
            branch_name = action.replace("CREATE_BRANCH:", "", 1).split("|", 1)[0].strip()
            if branch_name:
                self.vault.create_branch(branch_name)
            return

        if action.startswith("MOVE:"):
            filename, from_location, to_location = self._parse_move_action(action)
            self.vault.move_note_file(filename, from_location, to_location)
            return

        if action.startswith("RENAME_BRANCH:"):
            body = action.replace("RENAME_BRANCH:", "", 1)
            old_name, new_name = [part.strip() for part in body.split("->", 1)]
            self.vault.rename_branch(old_name, new_name)
            return

        if action.startswith("MERGE_BRANCH:"):
            body = action.replace("MERGE_BRANCH:", "", 1)
            source_part, target_branch = [part.strip() for part in body.split("->", 1)]
            source_branches = [part.strip() for part in source_part.split("+") if part.strip()]
            self.vault.create_branch(target_branch)

            for source_branch in source_branches:
                for note_file in self.vault.list_branch_notes(source_branch):
                    self.vault.move_note_file(note_file, source_branch, target_branch)

            for source_branch in source_branches:
                if source_branch != target_branch and not self.vault.list_branch_notes(source_branch):
                    self.vault.delete_branch(source_branch)
            return

        if action.startswith("DELETE_BRANCH:"):
            branch_name = action.replace("DELETE_BRANCH:", "", 1).strip()
            if branch_name:
                self.vault.delete_branch(branch_name)

    def _parse_move_action(self, action: str):
        """Parse MOVE actions in either old or new format."""
        body = action.replace("MOVE:", "", 1).strip()
        left, right = [part.strip() for part in body.split("->", 1)]
        to_location = "orphans" if right.lower() in {"orphan", "orphans"} else right

        if "|" in left:
            filename, from_location = [part.strip() for part in left.split("|", 1)]
        else:
            filename, from_location = left, "orphans"

        from_location = "orphans" if from_location.lower() in {"orphan", "orphans"} else from_location
        return filename, from_location, to_location

    def _remove_empty_branches(self):
        """Delete branches left empty after an upgrade plan."""
        for branch_name in self.vault.list_branches():
            if not self.vault.list_branch_notes(branch_name):
                self.vault.delete_branch(branch_name)

    def _rebuild_branch_summary(self, branch_name: str):
        """Regenerate msg.json for a branch from its current notes."""
        note_files_info = []
        for note_file in self.vault.list_branch_notes(branch_name):
            note_path = self.vault.branches_path / branch_name / note_file
            note = self.vault.read_note_file(note_path)
            if note:
                note_files_info.append(
                    {
                        "filename": note.filename,
                        "content": note.content,
                        "source": note.source,
                    }
                )

        if not note_files_info:
            return

        summary = self.llm.generate_branch_summary(branch_name, note_files_info)
        self.vault.write_branch_msg(branch_name, summary)

    def get_stats(self) -> Dict:
        """Return knowledge-base statistics for re stats."""
        state = self.vault.read_state()
        return {
            "orphans_count": state.orphans_count,
            "branches_count": state.branches_count,
            "sources_count": state.sources_count,
            "last_upgrade_at": state.last_upgrade_at,
            "upgrade_threshold": state.upgrade_threshold,
        }
