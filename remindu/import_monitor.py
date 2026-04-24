"""导入监控模块"""
from pathlib import Path
from typing import List


class ImportMonitor:
    """导入文件监控器"""

    def __init__(self, inbox_path: str = "data/inbox"):
        self.inbox_path = Path(inbox_path)
        self.inbox_path.mkdir(parents=True, exist_ok=True)

    def list_pending_files(self) -> List[Path]:
        """列出待导入文件"""
        if not self.inbox_path.exists():
            return []

        files = []
        for item in self.inbox_path.iterdir():
            if item.is_file() and item.name != '.gitkeep':
                files.append(item)

        return sorted(files)

    def get_file_content(self, file_path: Path) -> str:
        """读取文件内容"""
        try:
            return file_path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            # 尝试其他编码
            try:
                return file_path.read_text(encoding="gbk")
            except:
                return f"[无法读取文件内容: {file_path.name}]"

    def move_to_sources(self, file_path: Path, sources_path: Path) -> Path:
        """移动文件到 sources 目录"""
        sources_path.mkdir(parents=True, exist_ok=True)
        target_path = sources_path / file_path.name

        # 如果目标文件已存在，添加序号
        counter = 1
        while target_path.exists():
            stem = file_path.stem
            suffix = file_path.suffix
            target_path = sources_path / f"{stem}_{counter}{suffix}"
            counter += 1

        file_path.rename(target_path)
        return target_path
