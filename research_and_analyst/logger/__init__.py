"""Expose a single shared structured logger for the application."""

from .custom_logger import CustomLogger

# Create a single shared logger instance
GLOBAL_LOGGER = CustomLogger().get_logger("research_and_analyst")
