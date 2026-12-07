import unittest
from commons_video import parse_page, trusted
from video_library import MAX_BYTES

def page(license="Public domain", size=1200, host="upload.wikimedia.org"):
    return {"pageid":1,"title":"File:Music.webm","imageinfo":[{"url":"https://"+host+"/example.webm","descriptionurl":"https://commons.wikimedia.org/wiki/File:Music.webm","mime":"video/webm","mediatype":"VIDEO","size":size,"duration":20,"extmetadata":{"LicenseShortName":{"value":license}}}]}

class CommonsTests(unittest.TestCase):
    def test_eligible(self):
        self.assertEqual(parse_page(page())["source"],"commons")
        self.assertIsNotNone(parse_page(page("CC0")))
    def test_restrictions(self):
        self.assertIsNone(parse_page(page("All rights reserved")))
        self.assertIsNone(parse_page(page("CC BY-SA 4.0")))
        p=page()
        p["imageinfo"][0]["extmetadata"]["Restrictions"]={"value":"restricted"}
        self.assertIsNone(parse_page(p))
    def test_limits(self):
        self.assertIsNone(parse_page(page(size=MAX_BYTES+1)))
        self.assertIsNone(parse_page(page(host="localhost")))
    def test_url(self):
        self.assertFalse(trusted("https://upload.wikimedia.org@localhost/a","upload.wikimedia.org"))
        self.assertFalse(trusted("http://upload.wikimedia.org/a","upload.wikimedia.org"))
