"""Command-line interface for RemindU."""

import os
import re
import sys

from dotenv import load_dotenv

from .brain import Brain
from .import_monitor import ImportMonitor
from .llm import LLM
from .self_model import SelfModel
from .vault import Vault


class CLI:
    """Interactive terminal UI."""

    def __init__(self):
        load_dotenv()

        api_key = os.getenv("OPENAI_API_KEY")
        base_url = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
        model = os.getenv("OPENAI_MODEL", "gpt-4-turbo-preview")

        if not api_key:
            print("错误: 请在 .env 文件中设置 OPENAI_API_KEY")
            sys.exit(1)

        self.llm = LLM(api_key, base_url, model)
        self.vault = Vault()
        self.self_model = SelfModel(self.llm)
        self.import_monitor = ImportMonitor()
        self.brain = Brain(self.llm, self.vault, self.self_model, self.import_monitor)

        self.running = True
        self.pending_confirmation = None
        self.import_queue = []

    def run(self):
        """Run the interactive loop."""
        self.print_welcome()

        while self.running:
            try:
                user_input = input(self._get_prompt()).strip()
                if not user_input:
                    continue
                self.handle_input(user_input)
            except KeyboardInterrupt:
                print("\n\n使用 /exit 退出程序")
            except EOFError:
                break
            except Exception as exc:
                print(f"\n错误: {exc}")

    def print_welcome(self):
        """Print the welcome banner."""
        print("=" * 60)
        print("RemindU - 个人知识管理系统")
        print("=" * 60)
        print("\n输入 /help 查看帮助信息\n")

    def _get_prompt(self) -> str:
        """Build the prompt according to the current mode."""
        if self.brain.current_mode == "branch":
            return f"[{self.brain.current_branch}] > "
        if self.brain.current_mode == "single_note":
            return f"[{self.brain.current_note}] > "
        return "> "

    def _is_command(self, user_input: str) -> bool:
        """Return whether the current input is a supported command."""
        return (
            user_input.startswith("/")
            or user_input == "re"
            or user_input.startswith("re ")
        )

    def handle_input(self, user_input: str):
        """Route raw user input."""
        if self.pending_confirmation:
            self.handle_confirmation(user_input)
            return

        if self._is_command(user_input):
            self.handle_command(user_input)
        else:
            self.handle_conversation(user_input)

    def handle_command(self, command: str):
        """Handle slash commands and maintenance commands."""
        normalized = command.strip()

        if normalized == "re" or normalized.startswith("re "):
            parts = normalized.split(maxsplit=1)
            args = parts[1] if len(parts) > 1 else ""
            self.handle_maintenance_command("re", args)
            return

        if normalized.startswith("/re"):
            parts = normalized.split(maxsplit=1)
            args = parts[1] if len(parts) > 1 else ""
            self.handle_maintenance_command("/re", args)
            return

        if normalized.startswith("/edit"):
            self.cmd_edit(normalized[len("/edit"):])
            return

        if normalized.startswith("/regen"):
            self.cmd_regen(normalized[len("/regen"):])
            return

        if normalized.startswith("/search"):
            self.cmd_search(self._parse_command_argument(normalized, "/search"))
            return

        if normalized.startswith("/get"):
            self.cmd_get(self._parse_command_argument(normalized, "/get"))
            return

        parts = normalized.split(maxsplit=1)
        cmd = parts[0].lower()
        args = parts[1] if len(parts) > 1 else ""

        if cmd == "/help":
            self.show_help()
        elif cmd == "/import":
            self.cmd_import()
        elif cmd == "/save":
            self.cmd_save()
        elif cmd == "/put":
            self.cmd_put()
        elif cmd == "/branches":
            self.cmd_branches()
        elif cmd == "/exit":
            self.cmd_exit()
        elif cmd == "/ok":
            self.cmd_ok()
        elif cmd == "/cancel":
            self.cmd_cancel()
        else:
            print(f"未知命令: {cmd}")
            print("输入 /help 查看帮助")

    def handle_maintenance_command(self, cmd: str, args: str):
        """Handle maintenance commands."""
        if args == "upgrade":
            self.cmd_upgrade()
        elif args == "stats":
            self.cmd_stats()
        elif args == "config":
            self.cmd_config()
        else:
            print("未知维护命令")
            print("可用命令: re upgrade, re stats, re config")

    def show_help(self):
        """Show the help text."""
        print(
            """
命令列表:

交互命令:
  /import              - 导入 data/inbox/ 中的文件
  /save                - 保存当前对话到知识库
  /branches            - 浏览分支和未归类知识
  /search <关键词>     - 搜索知识库
  /put                 - 写入永久记忆
  /get <问题>          - 从永久记忆回答问题
  /exit                - 退出程序或当前模式
  /help                - 显示帮助信息

确认命令:
  /ok                  - 确认并执行
  /cancel              - 取消当前操作
  /edit<字段>内容      - 编辑草稿字段 (文件名/关键词/摘要)
  /regen               - 重新生成整条草稿
  /regen<字段>要求     - 按要求重生成指定字段

维护命令:
  re upgrade           - 执行知识库整理
  re stats             - 查看知识库统计
  re config            - 配置整理阈值
"""
        )

    def handle_conversation(self, user_input: str):
        """Handle normal conversation input."""
        response = self.brain.chat(user_input)
        print(f"\n{response}\n")

    def cmd_import(self):
        """Run the import flow."""
        if not self.import_queue:
            print("\n正在扫描 data/inbox/ ...")
            results = self.brain.import_files()

            if not results:
                print("inbox 为空，没有待导入文件。\n")
                return

            print(f"\n找到 {len(results)} 个文件:\n")
            for index, result in enumerate(results, start=1):
                print(f"{index}. {result['filename']}")

            print("\n开始处理...\n")
            self.import_queue = results

        self._present_next_import_draft()

    def cmd_save(self):
        """Save the current conversation."""
        print("\n正在提炼对话内容...")
        draft = self.brain.save_conversation()
        if not draft:
            print("没有对话内容可保存。\n")
            return

        self.pending_confirmation = {
            "type": "save",
            "draft": draft,
            "original_content": draft["conversation_text"],
            "content_type": "conversation",
        }
        self.show_draft(draft)

    def cmd_put(self):
        """Append content to forever memory."""
        print("\n请输入要写入永久记忆的内容（输入空行结束）:")
        lines = []
        while True:
            line = input()
            if not line:
                break
            lines.append(line)

        content = "\n".join(lines)
        if content.strip():
            self.brain.put_forever_memory(content)
            print("\n已写入永久记忆。\n")
        else:
            print("\n内容为空，已取消。\n")

    def cmd_get(self, question: str):
        """Answer from forever memory."""
        if not question:
            print("请提供问题，例如: /get 我的目标是什么\n")
            return

        print("\n正在查询永久记忆...")
        answer = self.brain.get_from_forever_memory(question)
        print(f"\n{answer}\n")

    def cmd_branches(self):
        """List branches and orphan notes."""
        print("\n正在加载分支信息...")
        data = self.brain.list_branches_and_orphans()
        entries = []

        if data["should_upgrade"]:
            print(
                f"\n提示: 当前有 {len(data['orphans'])} 条未归类知识，"
                "建议执行 re upgrade 整理知识库。\n"
            )

        if data["branches"]:
            print("=== 已归类分支 ===\n")
            for index, branch in enumerate(data["branches"], start=1):
                entries.append({"type": "branch", "name": branch["name"]})
                print(f"{len(entries)}. {branch['name']}")
                print(f"   {branch['summary'] or '暂无摘要'}")
                print(f"   ({branch['note_count']} 条笔记)\n")

        if data["orphans"]:
            print("=== 未归类知识 ===\n")
            for orphan in data["orphans"]:
                entries.append({"type": "orphan", "name": orphan["filename"]})
                print(f"{len(entries)}. {orphan['filename']}")
                print(f"   关键词: {', '.join(orphan['keywords'])}")
                print(f"   {orphan['summary']}\n")

        if not data["branches"] and not data["orphans"]:
            print("知识库为空。\n")
            return

        print("输入分支名称或笔记文件名进入，直接回车返回:")
        choice = input("> ").strip()
        if not choice:
            return

        selected = None
        if choice.isdigit():
            index = int(choice) - 1
            if 0 <= index < len(entries):
                selected = entries[index]
        else:
            selected = next((item for item in entries if item["name"] == choice), None)

        if not selected:
            print("\n未找到匹配项。\n")
            return

        if selected["type"] == "branch":
            self.brain.enter_branch(selected["name"])
            print(f"\n已进入分支: {selected['name']}\n")
        else:
            self.brain.enter_single_note(selected["name"])
            print(f"\n已进入笔记: {selected['name']}\n")

    def cmd_search(self, query: str):
        """Search the knowledge base."""
        if not query:
            print("请提供搜索关键词，例如: /search Python\n")
            return

        print("\n正在搜索...")
        result = self.brain.search(query)
        print(f"\n{result}\n")

    def cmd_exit(self):
        """Exit the current mode or the whole application."""
        if self.brain.current_mode != "normal":
            self.brain.exit_mode()
            print("\n已退出当前模式。\n")
        else:
            print("\n再见。\n")
            self.running = False

    def cmd_upgrade(self):
        """Preview an upgrade plan."""
        print("\n正在分析知识库...")
        plan = self.brain.upgrade_knowledge_base()
        if not plan or not plan.get("actions"):
            print("当前不需要整理。\n")
            return

        print("\n=== 整理计划 ===\n")
        print(plan["description"] or "无补充说明。")
        print("\n操作步骤:")
        for action in plan["actions"]:
            print(f"  - {action}")

        self.pending_confirmation = {"type": "upgrade", "plan": plan}
        print("\n确认执行? (/ok 确认, /cancel 取消)")

    def cmd_stats(self):
        """Show knowledge-base statistics."""
        stats = self.brain.get_stats()
        print("\n=== 知识库统计 ===\n")
        print(f"未归类知识: {stats['orphans_count']} 条")
        print(f"分支数量: {stats['branches_count']} 个")
        print(f"来源文件: {stats['sources_count']} 个")
        print(f"整理阈值: {stats['upgrade_threshold']} 条")
        print(f"上次整理: {stats['last_upgrade_at'] or '尚未执行'}")
        print()

    def cmd_config(self):
        """Configure the upgrade threshold."""
        state = self.vault.read_state()
        print(f"\n当前整理阈值: {state.upgrade_threshold} 条未归类知识")
        print("输入新阈值（直接回车保持不变）:")
        value = input("> ").strip()

        if not value:
            print("\n已取消。\n")
            return
        if not value.isdigit():
            print("\n请输入有效整数。\n")
            return

        threshold = int(value)
        self.vault.set_upgrade_threshold(threshold)
        print(f"\n阈值已更新为: {threshold}\n")

    def show_draft(self, draft: dict):
        """Display an extracted draft."""
        print("\n=== 提炼结果 ===\n")
        print(f"文件名: {draft['filename']}")
        print(f"关键词: {', '.join(draft['keywords'])}")
        print(f"摘要: {draft.get('summary', '')}")
        print("=" * 60)
        print("\n操作: /ok 确认 | /cancel 取消 | /edit<字段>内容 | /regen 或 /regen<字段>要求\n")

    def handle_confirmation(self, user_input: str):
        """Handle confirmation-stage commands."""
        if user_input == "/ok":
            self.cmd_ok()
        elif user_input == "/cancel":
            self.cmd_cancel()
        elif user_input.startswith("/edit"):
            self.cmd_edit(user_input[len("/edit"):])
        elif user_input.startswith("/regen"):
            self.cmd_regen(user_input[len("/regen"):])
        else:
            print("请使用 /ok, /cancel, /edit<字段>内容, /regen")

    def cmd_ok(self):
        """Confirm the current pending action."""
        if not self.pending_confirmation:
            print("没有待确认的操作。\n")
            return

        conf_type = self.pending_confirmation["type"]

        if conf_type == "import":
            file_path = self.pending_confirmation["file_path"]
            draft = self.pending_confirmation["draft"]
            queue_item = self.pending_confirmation["queue_item"]
            source_filename = self.brain.confirm_import(
                file_path,
                draft,
                source_filename=queue_item.get("source_filename"),
            )
            if source_filename:
                queue_item["source_filename"] = source_filename
                queue_item["draft_index"] += 1
                self.pending_confirmation = None

                if queue_item["draft_index"] < len(queue_item["drafts"]):
                    print("\n当前条目已导入，继续处理同一文件的下一条。\n")
                    self._present_next_import_draft()
                else:
                    print("\n导入成功！\n")
                    if self.import_queue:
                        self.import_queue.pop(0)
                    if self.import_queue:
                        self._present_next_import_draft()
            else:
                print("\n导入失败。\n")
                self.pending_confirmation = None

        elif conf_type == "save":
            draft = self.pending_confirmation["draft"]
            success = self.brain.confirm_save(draft)
            print("\n保存成功！\n" if success else "\n保存失败。\n")
            self.pending_confirmation = None

        elif conf_type == "upgrade":
            plan = self.pending_confirmation["plan"]
            success = self.brain.execute_upgrade_plan(plan)
            print("\n整理完成！\n" if success else "\n整理失败。\n")
            self.pending_confirmation = None

    def cmd_cancel(self):
        """Cancel the current pending action."""
        if not self.pending_confirmation:
            print("没有待确认的操作。\n")
            return

        if self.pending_confirmation.get("type") == "import":
            self.import_queue = []

        self.pending_confirmation = None
        print("\n已取消。\n")

    def cmd_edit(self, raw_args: str):
        """Edit a draft field during confirmation."""
        if not self.pending_confirmation:
            print("没有待确认的操作。\n")
            return

        draft = self.pending_confirmation.get("draft")
        if not draft:
            print("当前操作不支持编辑。\n")
            return

        field, value = self._parse_edit_command(raw_args)
        if not field:
            print("可编辑字段: 文件名, 关键词, 摘要\n")
            return
        if not value:
            print("请输入新的字段内容，例如: /edit<文件名>城市散步\n")
            return

        draft[field] = self._split_keywords(value) if field == "keywords" else value
        print("\n已更新。\n")
        self.show_draft(draft)

    def cmd_regen(self, raw_args: str = ""):
        """Regenerate the current draft."""
        if not self.pending_confirmation:
            print("没有待确认的操作。\n")
            return

        conf_type = self.pending_confirmation["type"]
        fields, instruction = self._parse_regen_command(raw_args)
        original_content = self.pending_confirmation.get("original_content", "")
        content_type = self.pending_confirmation.get("content_type", "document")

        if conf_type in {"import", "save"}:
            print("\n正在重新提炼...")
            draft = self.brain.regenerate_draft(
                original_content=original_content,
                draft=self.pending_confirmation["draft"],
                content_type=content_type,
                fields=fields,
                instruction=instruction,
            )
            if not draft:
                print("提炼失败。\n")
                return
            self.pending_confirmation["draft"] = draft
            if conf_type == "import":
                self.pending_confirmation["queue_item"]["drafts"][
                    self.pending_confirmation["queue_item"]["draft_index"]
                ] = draft
            self.show_draft(draft)
        else:
            print("当前操作不支持重新生成。\n")

    def _present_next_import_draft(self):
        """Present the next pending import draft."""
        while self.import_queue:
            item = self.import_queue[0]
            if "original_content" not in item:
                item["original_content"] = self.import_monitor.get_file_content(item["file_path"])
            if "drafts" not in item:
                item["drafts"] = self.brain.extract_file_content(item["file_path"])
                item["draft_index"] = 0
                item["source_filename"] = None

            drafts = item.get("drafts", [])
            draft_index = item.get("draft_index", 0)
            if not drafts:
                print(f"跳过 {item['filename']}：未能生成有效提炼结果。\n")
                self.import_queue.pop(0)
                continue
            if draft_index >= len(drafts):
                self.import_queue.pop(0)
                continue

            current_draft = drafts[draft_index]
            progress = f" ({draft_index + 1}/{len(drafts)})" if len(drafts) > 1 else ""
            print(f"--- 处理: {item['filename']}{progress} ---")
            self.pending_confirmation = {
                "type": "import",
                "file_path": item["file_path"],
                "draft": current_draft,
                "queue_item": item,
                "original_content": item["original_content"],
                "content_type": "document",
            }
            self.show_draft(current_draft)
            return

    def _parse_command_argument(self, command: str, prefix: str) -> str:
        """Parse `/cmd xxx` and `/cmd<xxx>` styles."""
        raw = command[len(prefix):].strip()
        tag, rest = self._extract_tagged_payload(raw)
        if tag is None:
            return raw
        return " ".join(part for part in [tag, rest] if part).strip()

    def _parse_edit_command(self, raw_args: str):
        """Parse `/edit<字段>内容` or `/edit 字段 内容`."""
        tag, rest = self._extract_tagged_payload(raw_args)
        if tag is None:
            parts = raw_args.strip().split(maxsplit=1)
            if len(parts) != 2:
                return None, ""
            tag, rest = parts[0], parts[1]

        return self._normalize_draft_field(tag), rest.strip()

    def _parse_regen_command(self, raw_args: str):
        """Parse `/regen<字段>要求` or bare `/regen`."""
        raw = raw_args.strip()
        if not raw:
            return None, ""

        tag, rest = self._extract_tagged_payload(raw)
        if tag is None:
            return None, raw

        fields = []
        for field_name in re.split(r"[,，]", tag):
            normalized = self._normalize_draft_field(field_name)
            if normalized and normalized not in fields:
                fields.append(normalized)

        return fields or None, rest.strip()

    def _extract_tagged_payload(self, raw: str):
        """Extract `<tag>rest` or `＜tag＞rest`."""
        stripped = raw.strip()
        match = re.match(r"^[<＜](.*?)[>＞](.*)$", stripped, flags=re.DOTALL)
        if not match:
            return None, stripped
        return match.group(1).strip(), match.group(2).strip()

    def _normalize_draft_field(self, field_name: str):
        """Normalize human-friendly draft field names."""
        field_map = {
            "文件名": "filename",
            "关键词": "keywords",
            "摘要": "summary",
            "filename": "filename",
            "keywords": "keywords",
            "summary": "summary",
        }
        return field_map.get(field_name.strip().lower(), field_map.get(field_name.strip()))

    def _split_keywords(self, value: str):
        return [item.strip() for item in re.split(r"[,，]", value) if item.strip()]


def main():
    """CLI entry point."""
    CLI().run()


if __name__ == "__main__":
    main()
