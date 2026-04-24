"""用户画像管理"""
import os
from pathlib import Path
from typing import Dict
from .llm import LLM


class SelfModel:
    """用户画像管理器"""

    def __init__(self, llm: LLM, base_path: str = "data"):
        self.llm = llm
        self.base_path = Path(base_path)
        self.self_model_path = self.base_path / "self-model"
        self.self_model_path.mkdir(parents=True, exist_ok=True)

        self.preferences_path = self.self_model_path / "preferences.md"
        self.thinking_style_path = self.self_model_path / "thinking_style.md"
        self.decision_rules_path = self.self_model_path / "decision_rules.md"
        self.goals_path = self.self_model_path / "goals.md"

        self._ensure_files()

    def _ensure_files(self):
        """确保所有文件存在"""
        for path in [self.preferences_path, self.thinking_style_path,
                     self.decision_rules_path, self.goals_path]:
            if not path.exists():
                path.write_text("", encoding="utf-8")

    def update_from_conversation(self, conversation_content: str):
        """从对话中更新用户画像"""
        # 读取现有画像
        current_profile = self._read_current_profile()

        # 调用 LLM 提取用户信息
        prompt = f"""请从以下对话中提取用户的个人信息，用于更新用户画像。

当前用户画像：
{current_profile}

新对话内容：
{conversation_content}

请按以下格式返回更新内容（如果某个方面没有新信息，返回 NONE）：

PREFERENCES:
[用户的偏好、习惯]

THINKING_STYLE:
[用户的思维方式、学习风格]

DECISION_RULES:
[用户的决策规则、原则]

GOALS:
[用户的目标、关注点]

要求：
1. 只提取明确表达的信息
2. 增量更新，不覆盖已有内容
3. 如果没有新信息，返回 NONE"""

        messages = [{"role": "user", "content": prompt}]
        response = self.llm._call(messages, temperature=0.3)

        # 解析并更新
        updates = self._parse_profile_update(response)
        self._apply_updates(updates)

    def _read_current_profile(self) -> str:
        """读取当前用户画像"""
        sections = []

        if self.preferences_path.exists():
            content = self.preferences_path.read_text(encoding="utf-8")
            if content.strip():
                sections.append(f"## Preferences\n{content}")

        if self.thinking_style_path.exists():
            content = self.thinking_style_path.read_text(encoding="utf-8")
            if content.strip():
                sections.append(f"## Thinking Style\n{content}")

        if self.decision_rules_path.exists():
            content = self.decision_rules_path.read_text(encoding="utf-8")
            if content.strip():
                sections.append(f"## Decision Rules\n{content}")

        if self.goals_path.exists():
            content = self.goals_path.read_text(encoding="utf-8")
            if content.strip():
                sections.append(f"## Goals\n{content}")

        return "\n\n".join(sections) if sections else "无现有画像"

    def _parse_profile_update(self, response: str) -> Dict[str, str]:
        """解析画像更新内容"""
        updates = {
            "preferences": "",
            "thinking_style": "",
            "decision_rules": "",
            "goals": ""
        }

        lines = response.strip().split('\n')
        current_section = None
        section_lines = []

        for line in lines:
            if line.startswith("PREFERENCES:"):
                if current_section and section_lines:
                    updates[current_section] = '\n'.join(section_lines).strip()
                current_section = "preferences"
                section_lines = []
            elif line.startswith("THINKING_STYLE:"):
                if current_section and section_lines:
                    updates[current_section] = '\n'.join(section_lines).strip()
                current_section = "thinking_style"
                section_lines = []
            elif line.startswith("DECISION_RULES:"):
                if current_section and section_lines:
                    updates[current_section] = '\n'.join(section_lines).strip()
                current_section = "decision_rules"
                section_lines = []
            elif line.startswith("GOALS:"):
                if current_section and section_lines:
                    updates[current_section] = '\n'.join(section_lines).strip()
                current_section = "goals"
                section_lines = []
            elif current_section:
                section_lines.append(line)

        # 处理最后一个section
        if current_section and section_lines:
            updates[current_section] = '\n'.join(section_lines).strip()

        return updates

    def _apply_updates(self, updates: Dict[str, str]):
        """应用更新到文件"""
        file_map = {
            "preferences": self.preferences_path,
            "thinking_style": self.thinking_style_path,
            "decision_rules": self.decision_rules_path,
            "goals": self.goals_path
        }

        for key, content in updates.items():
            if content and content.upper() != "NONE":
                file_path = file_map[key]
                existing = file_path.read_text(encoding="utf-8")

                # 增量追加
                if existing.strip():
                    new_content = f"{existing}\n\n{content}"
                else:
                    new_content = content

                file_path.write_text(new_content, encoding="utf-8")
