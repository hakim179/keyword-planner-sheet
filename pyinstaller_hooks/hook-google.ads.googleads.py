"""Collect Google Ads v24 modules that GoogleAdsClient imports dynamically."""

from PyInstaller.utils.hooks import collect_data_files, collect_submodules


hiddenimports = collect_submodules(
    "google.ads.googleads.v24",
    on_error="raise",
)
datas = collect_data_files(
    "google.ads.googleads",
    include_py_files=True,
)
