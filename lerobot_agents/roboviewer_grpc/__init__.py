"""Vendored RoboViewer gRPC stubs and a thin client helper.

Generated from ``robot_control.proto`` (pinned from roboviewer_client). Prefer
importing through :mod:`lerobot_agents.roboviewer_service`, which owns the
RobotService-compatible facade used by agent skills.
"""

from __future__ import annotations

from .client import RoboViewerGrpcClient

__all__ = ["RoboViewerGrpcClient"]
