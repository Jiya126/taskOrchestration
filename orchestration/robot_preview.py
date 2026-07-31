"""Robot goal preview pipeline with no LeRobot SDK dependency."""

from __future__ import annotations

from dataclasses import dataclass

from agents.robot_planner import RobotPlannerAgent
from agents.robot_preview import RobotPlanPreviewAgent, RobotPlanReviewerAgent
from orchestration.swarm import SwarmOrchestrator


@dataclass
class RobotPreviewOrchestrator(SwarmOrchestrator):
    """Run commander, memory, planning, preview, and review stages only."""

    def __post_init__(self) -> None:
        super().__post_init__()
        self.planner = RobotPlannerAgent()
        self.builder = RobotPlanPreviewAgent()
        self.reviewer = RobotPlanReviewerAgent()
