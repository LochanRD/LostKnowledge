import pytest

from lostknowledge.ids import canonical_video_id


@pytest.mark.parametrize("url,expected", [
    ("https://www.tiktokv.com/share/video/7234567890123456789/", "7234567890123456789"),
    ("https://www.tiktok.com/@some.user/video/7234567890123456789", "7234567890123456789"),
    ("https://www.tiktok.com/@u/video/7234567890123456789?is_from_webapp=1", "7234567890123456789"),
    ("https://m.tiktok.com/v/7234567890123456789.html", "7234567890123456789"),
    ("  https://www.tiktokv.com/share/video/7234567890123456789/  ", "7234567890123456789"),
    ("https://vm.tiktok.com/ZMabc123/", None),
    ("https://www.tiktok.com/music/x-1111111111111111111", None),
    ("", None),
])
def test_canonical_video_id(url, expected):
    assert canonical_video_id(url) == expected
