"""数据模型定义"""
from dataclasses import dataclass, field
from typing import List, Optional
from datetime import datetime


@dataclass
class KnowledgeNote:
    """单条知识笔记"""
    filename: str
    source: str
    keywords: List[str]
    summary: str
    content: str
    created_at: Optional[str] = None


@dataclass
class BranchSummary:
    """分支摘要"""
    branch_name: str
    summary: str
    keywords: List[str]
    note_files: List[str]
    source_files: List[str]
    updated_at: str


@dataclass
class SystemState:
    """系统状态"""
    last_upgrade_at: Optional[str] = None
    orphans_count: int = 0
    branches_count: int = 0
    branch_entries: List[dict] = field(default_factory=list)
    orphan_note_files: List[str] = field(default_factory=list)
    sources_count: int = 0
    upgrade_threshold: int = 10


@dataclass
class ConversationDraft:
    """对话提炼草稿"""
    filename: str
    keywords: List[str]
    summary: str
    content: str
    source_filename: str
