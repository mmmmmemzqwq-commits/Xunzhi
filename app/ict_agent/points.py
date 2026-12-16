"""Real local class incentive domain. No AI scoring or direct mastery mutation."""
import time
from .points_common import PointsCommon
from .points_ledger import PointsLedger
from .points_rules import PointsRules
from .points_events import PointsEvents
from .points_claims import PointsClaims
from .points_backfill import PointsBackfill
from .points_rewards import PointsRewards
from .points_redemptions import PointsRedemptions
from .points_sources import PointsSources
from .points_source_review import PointsSourceReview
from .points_lifecycle import PointsLifecycle
from .points_history import PointsHistory
from .points_billing import PointsBilling


class PointsService(PointsBilling,PointsHistory,PointsLifecycle,PointsSources,PointsSourceReview,PointsRedemptions,PointsRewards,PointsBackfill,PointsEvents,PointsClaims,PointsRules,PointsLedger,PointsCommon):
    def __init__(self,store,identity,*,clock=time.time,manual_only=False):
        super().__init__(store,identity,clock=clock)
        self.manual_only=manual_only
