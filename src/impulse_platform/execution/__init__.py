"""Execution adapters: dry_run сейчас, Bybit demo/live — следующий этап."""

from impulse_platform.execution.base import ExecutionPort
from impulse_platform.execution.dry_run import DryRunExecutor

__all__ = ["DryRunExecutor", "ExecutionPort"]
