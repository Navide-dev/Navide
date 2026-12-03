"""Moved to ``navide_plugin_sdk.plan_history``, which plugin backends bundle.

The core backend keeps importing it by this name (the GitWatcher plans sink,
plugin host events, storage cleanup). This module replaces itself with that
one, so both names are one module object: a patch through either reaches
every caller.
"""

import sys

from navide_plugin_sdk import plan_history as _module

sys.modules[__name__] = _module
