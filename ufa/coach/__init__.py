"""The generic coach for the FPS expansion (TRAINING-PLAN.md section 2)."""
from .coach import (COACH_VERSION, DESIRES, PARAMS, RULES, GenericCoach, RandomBody,
                    coach_fingerprint, visible_enemies)

__all__ = ["COACH_VERSION", "DESIRES", "PARAMS", "RULES", "GenericCoach", "RandomBody",
           "coach_fingerprint", "visible_enemies"]
