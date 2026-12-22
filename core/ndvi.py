"""NDVI arithmetic shared by downloads, previews and time series."""

from __future__ import annotations

NODATA = -9999.0


def compute_ndvi(red, nir, valid):
    """NDVI plus its validity; impossible values are never averaged.

    The catalogue offset can make very dark reflectances negative, which would
    otherwise yield indices far outside -1..1.
    """
    import numpy as np

    denominator = nir + red
    usable = valid & (denominator > 0)
    index = np.full(denominator.shape, NODATA, dtype="float32")
    np.divide(nir - red, denominator, out=index, where=usable)
    usable = usable & (np.abs(index) <= 1)
    index[~usable] = NODATA
    return index, usable
