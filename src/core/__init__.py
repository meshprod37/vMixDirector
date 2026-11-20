"""
Core package for vMix broadcast automation.
"""

from src.core.config_manager import ConfigManager
from src.core.models import (
    FUNCTION_METADATA,
    FunctionMetadata,
    TaskStatus,
    VMixFunction,
    VMixTask,
    get_function_metadata,
)
from src.core.scheduler import BroadcastScheduler
from src.core.vmix_client import VMixClient

__all__ = [
    "TaskStatus",
    "VMixFunction",
    "VMixTask",
    "VMixClient",
    "BroadcastScheduler",
    "ConfigManager",
    "FunctionMetadata",
    "FUNCTION_METADATA",
    "get_function_metadata",
]
