"""Sentinel Timeline."""


def classFactory(iface):
    from .sentinel_timeline_plugin import SentinelTimelinePlugin
    return SentinelTimelinePlugin(iface)
