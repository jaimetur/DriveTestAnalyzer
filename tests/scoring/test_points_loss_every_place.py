"""The Points Lost Map keeps every site and every stretch of the routes, however many a KPI loses points in (ticket #303)."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.modules.scoring.scoring_points_loss import AREA_COLUMN, OTHER, SHARE_COLUMN, SITE, STRETCH, area_shares

PLACES = 400


@pytest.mark.parametrize('columns, categorical', [(AREA_COLUMN, False), (SHARE_COLUMN, True)])
def test_every_site_and_stretch_keeps_its_share(columns, categorical):
    names = {SITE: [f'Vodafone\x1e{index}' for index in range(PLACES)],
             STRETCH: [f'Leeds-London\x1e{index},0' for index in range(PLACES)]}
    frame = pd.DataFrame({columns.format('City'): 'Leeds', **{columns.format(field): values for field, values in names.items()}})
    if categorical:
        frame = frame.astype('category')
    # Each place loses a little less than the one before it.
    weights = pd.Series(np.arange(PLACES, 0, -1, dtype=float))
    shares = area_shares(frame, weights)
    for field, values in names.items():
        assert OTHER not in shares[field]
        assert shares[field] == pytest.approx(dict(zip(values, weights / weights.sum())), abs=1e-6)
