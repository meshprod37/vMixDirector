"""
Configuration and preset manager for vMix broadcast automation profiles.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Tuple, Union

from src.core.models import TaskStatus, VMixTask

logger = logging.getLogger(__name__)


class ConfigManager:
    """
    Manages loading and saving broadcast automation presets to/from JSON files.
    Ensures safe atomic file writing and resets task lifecycle statuses upon load.
    """

    @staticmethod
    def save_preset(
        filepath: Union[str, Path],
        host: str,
        tasks: List[VMixTask],
    ) -> None:
        """
        Save the vMix host configuration and list of scheduled tasks to a JSON preset file.

        :param filepath: Target path for the preset file.
        :param host: vMix host URL (e.g. "http://127.0.0.1:8088").
        :param tasks: List of VMixTask objects to save.
        :raises OSError: If unable to write to the specified path.
        """
        target_path = Path(filepath).resolve()
        logger.info(
            "Saving broadcast preset with host '%s' and %d tasks to '%s'",
            host,
            len(tasks),
            target_path,
        )

        # Prepare JSON payload with human-readable indentation
        payload: Dict[str, Any] = {
            "version": "1.0",
            "host": host.strip(),
            "tasks": [task.model_dump(mode="json") for task in tasks],
        }

        # Ensure parent directory exists
        target_path.parent.mkdir(parents=True, exist_ok=True)

        # Atomic write to temporary file to prevent corrupted presets on write interrupts
        tmp_path = target_path.with_name(f"{target_path.name}.tmp")
        try:
            with open(tmp_path, "w", encoding="utf-8") as file:
                json.dump(payload, file, ensure_ascii=False, indent=4)
                file.flush()
                os.fsync(file.fileno())

            # Atomic replace
            tmp_path.replace(target_path)
            logger.info("Successfully saved preset to '%s'", target_path)

        except Exception as exc:
            logger.exception("Failed to save preset to '%s': %s", target_path, exc)
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
            raise

    @staticmethod
    def load_preset(
        filepath: Union[str, Path],
    ) -> Tuple[str, List[VMixTask]]:
        """
        Load a broadcast preset from a JSON file.
        Resets all task statuses to TaskStatus.PENDING and clears any previous error messages.

        :param filepath: Path to the preset JSON file.
        :return: Tuple of (host: str, tasks: list[VMixTask]).
        :raises FileNotFoundError: If the preset file does not exist.
        :raises ValueError: If the preset file format is invalid.
        """
        target_path = Path(filepath).resolve()
        logger.info("Loading broadcast preset from '%s'", target_path)

        if not target_path.is_file():
            error_msg = f"Preset file not found: {target_path}"
            logger.error(error_msg)
            raise FileNotFoundError(error_msg)

        try:
            with open(target_path, "r", encoding="utf-8") as file:
                data = json.load(file)
        except json.JSONDecodeError as exc:
            error_msg = f"Preset file contains invalid JSON: {target_path} (error: {exc})"
            logger.error(error_msg)
            raise ValueError(error_msg) from exc

        if not isinstance(data, dict):
            error_msg = f"Preset root must be a JSON object, got: {type(data).__name__}"
            logger.error(error_msg)
            raise ValueError(error_msg)

        host = str(data.get("host", "http://127.0.0.1:8088")).strip()
        raw_tasks = data.get("tasks", [])

        if not isinstance(raw_tasks, list):
            error_msg = f"Expected 'tasks' field to be a list, got: {type(raw_tasks).__name__}"
            logger.error(error_msg)
            raise ValueError(error_msg)

        tasks: List[VMixTask] = []
        for index, item in enumerate(raw_tasks):
            try:
                task = VMixTask(**item)
                # Requirement: reset status to PENDING and clear previous error messages upon loading
                task.status = TaskStatus.PENDING
                task.error_message = None
                tasks.append(task)
            except Exception as exc:
                error_msg = f"Failed to parse task #{index} in preset: {exc}"
                logger.error(error_msg)
                raise ValueError(error_msg) from exc

        logger.info("Successfully loaded preset: host='%s', tasks_count=%d", host, len(tasks))
        return host, tasks

