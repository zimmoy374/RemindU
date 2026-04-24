"""LLM interaction helpers."""

import re
from datetime import datetime
from typing import Any, Dict, List, Optional

from openai import OpenAI

from .models import BranchSummary


class LLM:
    """Wrap OpenAI calls for extraction, search, and branch management."""

    def __init__(self, api_key: str, base_url: str, model: str):
        self.client = OpenAI(api_key=api_key, base_url=base_url)
        self.model = model

    def _call(self, messages: List[Dict[str, str]], temperature: float = 0.7) -> str:
        """Call the chat-completions API and return plain text."""
        response = self.client.chat.completions.create(
            model=self.model,
            messages=messages,
            temperature=temperature,
        )
        return response.choices[0].message.content or ""

    def chat(self, messages: List[Dict[str, str]], temperature: float = 0.7) -> str:
        """Run a plain chat completion."""
        return self._call(messages, temperature=temperature)

    def extract_content(self, content: str, content_type: str = "document") -> Any:
        """Extract a structured draft from a document or conversation."""
        if content_type == "document":
            prompt = f"""请提炼以下文档内容：

{content}

如果文档主题一致，提炼为 1 条知识；如果文档明显包含多个主题、信息一致性较低，请按主题拆成多条知识。

请严格按以下格式返回，可返回 1 条或多条：
<<<NOTE>>>
FILENAME: [简短清晰的文件名，不超过20字]
KEYWORDS: [3-5个关键词，用逗号分隔]
SUMMARY: [一句话总结，不超过100字]
CONTENT:
[提炼后的正文内容，保留核心信息，不过度扩写]
<<<END_NOTE>>>

要求：
1. 只提炼，不替用户决策。
2. 不要输出格式说明之外的内容。
3. 文件名和摘要要适合快速浏览与后续检索。
4. 如果拆分，多条知识之间不要重复大段内容。"""
        else:
            prompt = f"""请提炼以下对话内容：

{content}

请严格按以下格式返回 1 条知识：
<<<NOTE>>>
FILENAME: [简短清晰的文件名，不超过20字]
KEYWORDS: [3-5个关键词，用逗号分隔]
SUMMARY: [一句话总结，不超过100字]
CONTENT:
## 用户目的与需求
[用户想解决的问题、目标或约束]

## AI 回复提炼
[AI 给出的关键信息、方案与注意点]
<<<END_NOTE>>>

要求：
1. 保留核心信息，不要保存完整聊天记录。
2. 必须用两段结构保存：用户需求 + AI 回复提炼。
3. 文件名和关键词要便于后续检索。"""

        response = self._call([{"role": "user", "content": prompt}], temperature=0.3)
        notes = self._parse_extraction_notes(response)
        if content_type == "document":
            return notes
        return notes[0] if notes else self._empty_extraction()

    def regenerate_draft(
        self,
        original_content: str,
        current_draft: Dict[str, Any],
        content_type: str = "document",
        fields: Optional[List[str]] = None,
        instruction: str = "",
    ) -> Dict[str, Any]:
        """Regenerate one draft with optional field constraints."""
        regenerate_all = not fields
        target_fields = set(fields or [])
        visible_labels = {
            "filename": "文件名",
            "keywords": "关键词",
            "summary": "摘要",
        }

        if regenerate_all:
            field_instruction = "重新生成整条草稿，包括文件名、关键词、摘要和正文内容。"
        else:
            selected = "、".join(visible_labels[field] for field in fields if field in visible_labels)
            field_instruction = (
                f"只重新生成以下字段：{selected}。"
                "未列出的字段必须保持当前草稿原值，尤其不要改动 CONTENT。"
            )

        content_requirement = (
            "CONTENT 必须继续保留核心信息，不过度扩写。"
            if content_type == "document"
            else "CONTENT 必须继续保持“用户目的与需求 + AI 回复提炼”的两段结构。"
        )

        prompt = f"""你正在修改一条已经提炼好的知识草稿。

原始内容：
{original_content}

当前草稿：
FILENAME: {current_draft.get("filename", "")}
KEYWORDS: {", ".join(current_draft.get("keywords", []))}
SUMMARY: {current_draft.get("summary", "")}
CONTENT:
{current_draft.get("content", "")}

用户补充要求：
{instruction or "无，按当前语义自然优化。"}

请根据原始内容和当前草稿重新生成结果。
{field_instruction}
{content_requirement}

请严格按以下格式返回 1 条知识：
<<<NOTE>>>
FILENAME: [结果]
KEYWORDS: [结果]
SUMMARY: [结果]
CONTENT:
[结果]
<<<END_NOTE>>>"""

        response = self._call([{"role": "user", "content": prompt}], temperature=0.3)
        regenerated = self._parse_extraction_notes(response)
        draft = regenerated[0] if regenerated else self._empty_extraction()

        if regenerate_all:
            return {
                "filename": draft["filename"] or current_draft.get("filename", ""),
                "keywords": draft["keywords"] or current_draft.get("keywords", []),
                "summary": draft["summary"] or current_draft.get("summary", ""),
                "content": draft["content"] or current_draft.get("content", ""),
            }

        merged = dict(current_draft)
        for field in ("filename", "keywords", "summary"):
            if field in target_fields:
                merged[field] = draft[field] or current_draft.get(field, "")
        return merged

    def _empty_extraction(self) -> Dict[str, Any]:
        return {
            "filename": "",
            "keywords": [],
            "summary": "",
            "content": "",
        }

    def _parse_extraction_notes(self, response: str) -> List[Dict[str, Any]]:
        """Parse one or more extraction notes."""
        blocks = re.findall(r"<<<NOTE>>>\s*(.*?)\s*<<<END_NOTE>>>", response, flags=re.DOTALL)
        parsed = [self._parse_single_extraction(block) for block in blocks]
        parsed = [item for item in parsed if self._has_extraction_content(item)]
        if parsed:
            return parsed

        fallback = self._parse_single_extraction(response)
        return [fallback] if self._has_extraction_content(fallback) else []

    def _parse_single_extraction(self, response: str) -> Dict[str, Any]:
        """Parse a single extraction response."""
        result = self._empty_extraction()

        content_lines = []
        in_content = False
        for line in response.strip().split("\n"):
            if line.startswith("FILENAME:"):
                result["filename"] = line.replace("FILENAME:", "", 1).strip()
            elif line.startswith("KEYWORDS:"):
                keywords_str = line.replace("KEYWORDS:", "", 1).strip()
                result["keywords"] = self._split_keywords(keywords_str)
            elif line.startswith("SUMMARY:"):
                result["summary"] = line.replace("SUMMARY:", "", 1).strip()
            elif line.startswith("CONTENT:"):
                in_content = True
            elif in_content:
                content_lines.append(line)

        result["content"] = "\n".join(content_lines).strip()
        return result

    def _has_extraction_content(self, extraction: Dict[str, Any]) -> bool:
        return any(
            [
                extraction.get("filename"),
                extraction.get("keywords"),
                extraction.get("summary"),
                extraction.get("content"),
            ]
        )

    def _split_keywords(self, keywords: str) -> List[str]:
        return [keyword.strip() for keyword in re.split(r"[,，]", keywords) if keyword.strip()]

    def generate_branch_plan(self, orphans_info: List[Dict], branches_info: List[Dict]) -> Dict:
        """Generate a branch-upgrade plan."""
        orphans_text = "\n".join(
            f"- {item['filename']}: {item['summary']} | keywords={', '.join(item.get('keywords', []))}"
            for item in orphans_info
        )
        branches_text = "\n".join(
            f"- {item['name']}: {item.get('summary', '')} | notes={', '.join(item.get('note_files', []))}"
            for item in branches_info
        )

        prompt = f"""请分析以下知识库状态，并生成整理计划。

## 未归类知识 (orphans)
{orphans_text if orphans_text else "无"}

## 现有分支
{branches_text if branches_text else "无"}

请严格按以下格式返回：

PLAN:
[整理思路说明]

ACTIONS:
- CREATE_BRANCH: [新分支名] | [说明]
- MOVE: [文件名] | [来源位置] -> [目标位置]
- RENAME_BRANCH: [旧分支名] -> [新分支名]
- MERGE_BRANCH: [分支A] + [分支B] -> [目标分支名]
- DELETE_BRANCH: [分支名]

动作规则：
1. `MOVE` 的来源和目标位置只能是 `orphans` 或某个分支名。
2. “拆分分支”请用 `CREATE_BRANCH + MOVE + DELETE_BRANCH` 表达。
3. “分支移回 orphan”请用 `MOVE: xxx.md | 某分支 -> orphans` 表达。
4. “分支间移动”请用 `MOVE: xxx.md | 分支A -> 分支B` 表达。

原则：
1. 只在真正相关时整理，不强行归类。
2. 不为了减少数量而合并。
3. 内容单独存在更合理时，就保留在 `orphans`。
4. 不要重写单条知识正文，只做搬运、归类、分支重命名和分支摘要更新。"""

        response = self._call([{"role": "user", "content": prompt}], temperature=0.4)
        return self._parse_branch_plan(response)

    def _parse_branch_plan(self, response: str) -> Dict:
        """Parse a branch plan response."""
        plan = {"description": "", "actions": []}
        plan_lines = []
        in_plan = False
        in_actions = False

        for raw_line in response.strip().split("\n"):
            line = raw_line.strip()
            if line.startswith("PLAN:"):
                in_plan = True
                in_actions = False
                continue
            if line.startswith("ACTIONS:"):
                in_plan = False
                in_actions = True
                continue
            if in_plan and line:
                plan_lines.append(line)
            elif in_actions and line.startswith("-"):
                plan["actions"].append(line[1:].strip())

        plan["description"] = "\n".join(plan_lines).strip()
        return plan

    def generate_branch_summary(self, branch_name: str, note_files: List[Dict]) -> BranchSummary:
        """Generate a fresh msg.json summary for a branch."""
        notes_text = "\n".join(
            f"- {item['filename']}: {item['content'][:200]}"
            for item in note_files
        )

        prompt = f"""请为以下分支生成摘要：

分支名称: {branch_name}

分支内知识：
{notes_text}

请严格按以下格式返回：
SUMMARY: [一句话描述该分支]
KEYWORDS: [3-5个关键词，用逗号分隔]

要求：
1. 摘要要准确反映分支主题。
2. 关键词要覆盖分支核心内容。"""

        response = self._call([{"role": "user", "content": prompt}], temperature=0.3)

        summary_text = ""
        keywords = []
        for line in response.strip().split("\n"):
            if line.startswith("SUMMARY:"):
                summary_text = line.replace("SUMMARY:", "", 1).strip()
            elif line.startswith("KEYWORDS:"):
                keywords = [
                    keyword.strip()
                    for keyword in line.replace("KEYWORDS:", "", 1).strip().split(",")
                    if keyword.strip()
                ]

        note_filenames = [item["filename"] for item in note_files]
        source_files = sorted({item["source"] for item in note_files if item.get("source")})
        return BranchSummary(
            branch_name=branch_name,
            summary=summary_text,
            keywords=keywords,
            note_files=note_filenames,
            source_files=source_files,
            updated_at=datetime.now().isoformat(),
        )

    def answer_with_memory(self, question: str, memory_content: str) -> str:
        """Answer using forever_memory.md only."""
        prompt = f"""请仅根据以下永久记忆内容回答问题。

永久记忆：
{memory_content}

问题：{question}

要求：
1. 只能使用永久记忆中的信息。
2. 如果没有相关信息，要明确说明。"""

        return self._call([{"role": "user", "content": prompt}], temperature=0.3)

    def answer_with_branch_context(self, question: str, context: str) -> str:
        """Answer using the provided branch or note context."""
        prompt = f"""请根据以下知识内容回答问题。

知识内容：
{context}

问题：{question}

要求：
1. 只基于提供的知识内容回答。
2. 如果信息不足，要明确说明。"""

        return self._call([{"role": "user", "content": prompt}], temperature=0.3)

    def search_relevant_content(self, query: str, candidates: List[Dict]) -> List[str]:
        """Choose the most relevant branch/orphan candidates for a search query."""
        candidate_lines = []
        for candidate in candidates:
            notes = candidate.get("note_files", [])
            notes_text = f" | note_files={', '.join(notes)}" if notes else ""
            candidate_lines.append(
                f"- {candidate['name']}: {candidate.get('summary', '')}{notes_text}"
            )

        prompt = f"""请从以下候选项中找出与查询最相关的项（最多3个）。

查询：{query}

候选项：
{chr(10).join(candidate_lines)}

请只返回候选项名称，每行一个，不要输出其他内容。"""

        response = self._call([{"role": "user", "content": prompt}], temperature=0.2)
        results = []
        for line in response.strip().split("\n"):
            cleaned = line.strip().lstrip("-").strip()
            if cleaned:
                results.append(cleaned)
        return results[:3]
