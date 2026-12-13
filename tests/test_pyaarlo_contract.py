"""Contract tests against the REAL installed pyaarlo package (no network).

The adapter's status-only guarantee depends on a few facts about how
pyaarlo is built. The other tests use a fake pyaarlo, so they cannot notice
if a new pyaarlo release changes these facts. These tests check the real
package, so a breaking upgrade fails CI instead of silently fetching media.
"""

import pytest

# Skip (rather than fail) if pyaarlo isn't installed, e.g. a minimal dev setup.
pyaarlo = pytest.importorskip("pyaarlo")


def test_package_exposes_the_names_the_adapter_swaps():
    assert hasattr(pyaarlo, "PyArlo")
    assert hasattr(pyaarlo, "ArloMediaLibrary")


def test_pyarlo_builds_its_media_library_from_the_module_level_name():
    # The swap in ArloStatusSource.connect() only works if PyArlo.__init__
    # looks up ``ArloMediaLibrary`` as a global of the pyaarlo package.
    assert pyaarlo.PyArlo.__module__ == "pyaarlo"
    assert "ArloMediaLibrary" in pyaarlo.PyArlo.__init__.__code__.co_names


@pytest.mark.parametrize("method", ["_refresh_camera_media", "_refresh_camera_thumbnails"])
def test_media_refresh_methods_we_override_still_exist(method):
    assert callable(getattr(pyaarlo.PyArlo, method, None))


def test_devices_offer_raw_attribute_lookup():
    from pyaarlo.device import ArloDevice
    assert callable(getattr(ArloDevice, "attribute", None))


def test_save_state_false_disables_the_status_cache_file():
    # If this breaks, pyaarlo would reload last run's readings at start-up.
    from pyaarlo.cfg import ArloCfg

    class _Quiet:
        def debug(self, msg):
            pass

    assert ArloCfg(_Quiet(), save_state=False).state_file is None
    assert ArloCfg(_Quiet(), save_state=True).state_file.endswith("aarlo.pickle")


def test_live_values_are_stored_under_class_id_attribute_keys():
    from pyaarlo.storage import ArloStorage
    from pyaarlo.super import ArloSuper

    assert callable(getattr(ArloSuper, "_to_storage_key", None))
    assert callable(getattr(ArloStorage, "get_matching", None))
