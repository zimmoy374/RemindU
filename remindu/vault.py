"""Knowledge vault filesystem management."""

import json
import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from .models import BranchSummary, KnowledgeNote, SystemState


class Vault:
    """Manage the filesystem-backed knowledge vault."""

    DEFAULT_UPGRADE_THRESHOLD = 10
    BRANCH_AUXILIARY_FILES = {"branch_map.md", "msg.json"}

    def __init__(self, base_path: str = "data"):
        self.base_path = Path(base_path)
        self.vault_path = self.base_path / "vault"
        self.sources_path = self.base_path / "sources"
        self.orphans_path = self.vault_path / "orphans"
        self.branches_path = self.vault_path / "branches"
        self.forever_memory_path = self.vault_path / "forever_memory.md"
        self.knowledge_map_path = self.vault_path / "knowledge_map.md"
        self.system_path = self.base_path / "system"
        self.state_path = self.system_path / "state.json"

        self._ensure_directories()

    def _ensure_directories(self):
        """Ensure all required directories and base files exist."""
        self.orphans_path.mkdir(parents=True, exist_ok=True)
        self.branches_path.mkdir(parents=True, exist_ok=True)
        self.sources_path.mkdir(parents=True, exist_ok=True)
        self.system_path.mkdir(parents=True, exist_ok=True)

        if not self.forever_memory_path.exists():
            self.forever_memory_path.write_text("", encoding="utf-8")

    @staticmethod
    def sanitize_filename(name: str) -> str:
        """Sanitize a filename for Windows while keeping it readable."""
        name = re.sub(r'[<>:"/\\|?*]', "", name)
        name = re.sub(r"\s+", " ", name).strip().strip(".")
        return name or "untitled"

    def _ensure_markdown_filename(self, filename: str) -> str:
        clean_filename = self.sanitize_filename(filename)
        return clean_filename if clean_filename.endswith(".md") else f"{clean_filename}.md"

    def _resolve_note_path(self, filename: str, location: str) -> Path:
        if location == "orphans":
            return self.orphans_path / filename
        return self.branches_path / location / filename

    def _unique_note_path(self, file_path: Path) -> Path:
        if not file_path.exists():
            return file_path

        stem = file_path.stem
        suffix = file_path.suffix
        counter = 1

        while True:
            candidate = file_path.with_name(f"{stem}_{counter}{suffix}")
            if not candidate.exists():
                return candidate
            counter += 1

    def create_note_file(
        self,
        filename: str,
        source: str,
        keywords: List[str],
        summary: str,
        content: str,
        location: str = "orphans",
    ) -> Path:
        """Create a note file in orphans or inside a branch."""
        clean_filename = self._ensure_markdown_filename(filename)
        keywords_str = ", ".join(keyword.strip() for keyword in keywords if keyword.strip())
        file_content = (
            f"source: {source}\n"
            f"keywords: {keywords_str}\n"
            f"summary: {summary.strip()}\n\n"
            f"{content}"
        ).strip() + "\n"

        if location == "orphans":
            target_dir = self.orphans_path
        else:
            target_dir = self.branches_path / self.sanitize_filename(location)
            target_dir.mkdir(parents=True, exist_ok=True)

        file_path = self._unique_note_path(target_dir / clean_filename)
        file_path.write_text(file_content, encoding="utf-8")
        return file_path

    def read_note_file(self, file_path: Path) -> Optional[KnowledgeNote]:
        """Read a knowledge note file."""
        if not file_path.exists() or not file_path.is_file():
            return None

        lines = file_path.read_text(encoding="utf-8").splitlines()
        if len(lines) < 2:
            return None
        if not lines[0].startswith("source:") or not lines[1].startswith("keywords:"):
            return None

        source = lines[0].replace("source:", "", 1).strip()
        keywords_str = lines[1].replace("keywords:", "", 1).strip()
        keywords = [keyword.strip() for keyword in keywords_str.split(",") if keyword.strip()]
        summary = ""
        content_start = 2
        if len(lines) >= 3 and lines[2].startswith("summary:"):
            summary = lines[2].replace("summary:", "", 1).strip()
            content_start = 3

        while content_start < len(lines) and not lines[content_start].strip():
            content_start += 1

        note_content = "\n".join(lines[content_start:]).strip()

        return KnowledgeNote(
            filename=file_path.name,
            source=source,
            keywords=keywords,
            summary=summary,
            content=note_content,
        )

    def read_note_source(self, file_path: Path) -> Optional[str]:
        """Return the source field from a note file."""
        note = self.read_note_file(file_path)
        return note.source if note else None

    def append_forever_memory(self, content: str):
        """Append content to forever memory."""
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        entry = f"\n---\n[{timestamp}]\n{content}\n"
        with open(self.forever_memory_path, "a", encoding="utf-8") as file:
            file.write(entry)

    def read_forever_memory(self) -> str:
        """Read forever memory."""
        if not self.forever_memory_path.exists():
            return ""
        return self.forever_memory_path.read_text(encoding="utf-8")

    def create_branch(self, branch_name: str) -> Path:
        """Create a branch directory."""
        clean_name = self.sanitize_filename(branch_name)
        branch_path = self.branches_path / clean_name
        branch_path.mkdir(parents=True, exist_ok=True)
        return branch_path

    def rename_branch(self, old_name: str, new_name: str) -> Optional[Path]:
        """Rename a branch directory."""
        old_path = self.branches_path / old_name
        if not old_path.exists():
            return None

        new_path = self.branches_path / self.sanitize_filename(new_name)
        old_path.rename(new_path)
        return new_path

    def delete_branch(self, branch_name: str):
        """Delete a branch directory and all its auxiliary files."""
        branch_path = self.branches_path / branch_name
        if branch_path.exists():
            shutil.rmtree(branch_path)

    def move_note_file(self, filename: str, from_location: str, to_location: str) -> Optional[Path]:
        """Move a note file between orphans and branches."""
        from_path = self._resolve_note_path(filename, from_location)
        if not from_path.exists():
            return None

        if to_location == "orphans":
            to_path = self.orphans_path / filename
        else:
            target_branch = self.branches_path / self.sanitize_filename(to_location)
            target_branch.mkdir(parents=True, exist_ok=True)
            to_path = target_branch / filename

        if from_path == to_path:
            return to_path
        if to_path.exists():
            raise FileExistsError(f"Target note already exists: {to_path}")

        from_path.rename(to_path)
        return to_path

    def write_branch_msg(self, branch_name: str, summary: BranchSummary):
        """Write the branch summary file."""
        branch_path = self.create_branch(branch_name)
        msg_path = branch_path / "msg.json"
        msg_data = {
            "branch_name": summary.branch_name,
            "summary": summary.summary,
            "keywords": summary.keywords,
            "note_files": summary.note_files,
            "source_files": summary.source_files,
            "updated_at": summary.updated_at,
        }
        with open(msg_path, "w", encoding="utf-8") as file:
            json.dump(msg_data, file, ensure_ascii=False, indent=2)

    def read_branch_msg(self, branch_name: str) -> Optional[BranchSummary]:
        """Read a branch summary file."""
        msg_path = self.branches_path / branch_name / "msg.json"
        if not msg_path.exists():
            return None

        with open(msg_path, "r", encoding="utf-8") as file:
            data = json.load(file)

        return BranchSummary(**data)

    def list_branches(self) -> List[str]:
        """List all branch directory names."""
        if not self.branches_path.exists():
            return []
        return sorted(directory.name for directory in self.branches_path.iterdir() if directory.is_dir())

    def list_orphans(self) -> List[str]:
        """List all orphan note filenames."""
        if not self.orphans_path.exists():
            return []
        return sorted(
            file.name for file in self.orphans_path.iterdir() if file.is_file() and file.suffix == ".md"
        )

    def list_branch_notes(self, branch_name: str) -> List[str]:
        """List note filenames in a branch, excluding auxiliary files."""
        branch_path = self.branches_path / branch_name
        if not branch_path.exists():
            return []
        return sorted(
            file.name
            for file in branch_path.iterdir()
            if file.is_file()
            and file.suffix == ".md"
            and file.name not in self.BRANCH_AUXILIARY_FILES
        )

    def rebuild_derived_files(
        self,
        last_upgrade_at: Optional[str] = None,
        upgrade_threshold: Optional[int] = None,
    ):
        """Rebuild all derived files from the filesystem state."""
        self.rebuild_state(last_upgrade_at=last_upgrade_at, upgrade_threshold=upgrade_threshold)
        self.rebuild_knowledge_map()
        self.rebuild_branch_maps()

    def rebuild_state(
        self,
        last_upgrade_at: Optional[str] = None,
        upgrade_threshold: Optional[int] = None,
    ):
        """Rebuild state.json from the actual filesystem layout."""
        existing_state = self.read_state()
        effective_last_upgrade_at = (
            last_upgrade_at if last_upgrade_at is not None else existing_state.last_upgrade_at
        )
        effective_threshold = (
            upgrade_threshold
            if upgrade_threshold is not None
            else existing_state.upgrade_threshold or self.DEFAULT_UPGRADE_THRESHOLD
        )

        orphans = self.list_orphans()
        branches = self.list_branches()
        sources = list(self.sources_path.glob("*")) if self.sources_path.exists() else []

        branch_entries = []
        for branch_name in branches:
            msg = self.read_branch_msg(branch_name)
            note_files = self.list_branch_notes(branch_name)
            branch_entries.append(
                {
                    "name": branch_name,
                    "summary": msg.summary if msg else "",
                    "note_files": note_files,
                }
            )

        state = SystemState(
            last_upgrade_at=effective_last_upgrade_at,
            orphans_count=len(orphans),
            branches_count=len(branches),
            branch_entries=branch_entries,
            orphan_note_files=orphans,
            sources_count=len(sources),
            upgrade_threshold=effective_threshold,
        )

        with open(self.state_path, "w", encoding="utf-8") as file:
            json.dump(
                {
                    "last_upgrade_at": state.last_upgrade_at,
                    "orphans_count": state.orphans_count,
                    "branches_count": state.branches_count,
                    "branch_entries": state.branch_entries,
                    "orphan_note_files": state.orphan_note_files,
                    "sources_count": state.sources_count,
                    "upgrade_threshold": state.upgrade_threshold,
                },
                file,
                ensure_ascii=False,
                indent=2,
            )

    def set_upgrade_threshold(self, value: int):
        """Persist the upgrade threshold inside state.json."""
        self.rebuild_state(upgrade_threshold=value)

    def read_state(self) -> SystemState:
        """Read the current state.json file."""
        if not self.state_path.exists():
            return SystemState(upgrade_threshold=self.DEFAULT_UPGRADE_THRESHOLD)

        with open(self.state_path, "r", encoding="utf-8") as file:
            data = json.load(file)

        if not data.get("upgrade_threshold"):
            data["upgrade_threshold"] = self.DEFAULT_UPGRADE_THRESHOLD
        return SystemState(**data)

    def rebuild_knowledge_map(self):
        """Rebuild the vault-level knowledge map for Obsidian."""
        lines = ["# Knowledge Map\n\n"]

        branches = self.list_branches()
        if branches:
            lines.append("## Branches\n\n")
            for branch in branches:
                lines.append(f"- [[branches/{branch}/branch_map|{branch}]]\n")
            lines.append("\n")

        orphans = self.list_orphans()
        if orphans:
            lines.append("## Orphans\n\n")
            for orphan in orphans:
                orphan_name = orphan.removesuffix(".md")
                lines.append(f"- [[orphans/{orphan_name}|{orphan_name}]]\n")

        self.knowledge_map_path.write_text("".join(lines), encoding="utf-8")

    def rebuild_branch_maps(self):
        """Rebuild every branch_map.md file."""
        for branch_name in self.list_branches():
            self._rebuild_single_branch_map(branch_name)

    def _rebuild_single_branch_map(self, branch_name: str):
        """Rebuild a single branch_map.md file."""
        branch_path = self.branches_path / branch_name
        map_path = branch_path / "branch_map.md"

        lines = [f"# {branch_name}\n\n"]
        notes = self.list_branch_notes(branch_name)
        if notes:
            lines.append("## Notes\n\n")
            for note in notes:
                note_name = note.removesuffix(".md")
                lines.append(f"- [[branches/{branch_name}/{note_name}|{note_name}]]\n")

        map_path.write_text("".join(lines), encoding="utf-8")
