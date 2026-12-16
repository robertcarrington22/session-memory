import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from mcp import Client, StdioServerParameters
from memory import Memory

class Cases(unittest.TestCase):
    def setUp(self):
        self.root=tempfile.TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        self.a=Memory("pilot","alex",self.root.name)
        self.b=Memory("pilot","jamie",self.root.name)

    def test_scope(self):
        self.a.save("note","Private","Remember project X.","owner")
        self.assertEqual(self.b.browse()["total"],0)
        with self.assertRaises(ValueError):
            self.b.read("me:note",True)
        self.a.save("note","Approved","Reviewed team guidance.","editor",team=True)
        self.assertEqual(self.b.browse()["total"],1)
        self.assertEqual(Memory("other","alex",self.root.name).browse()["total"],0)
        with self.assertRaises(ValueError):
            self.a.save("leak","Policy","Draft","editor",team=True,depends_on={"me:note":1})

    def test_revision_and_correction(self):
        a=self.a
        x=a.save("platform","Deployment","React","release 7")
        self.assertEqual(a.save("platform","Deployment","React","release 7")["status"],"unchanged")
        y=a.save("guide","Guide","Use React","handbook",depends_on={"me:platform":x["revision"]})
        a.save("task","New app","Follow the guide","lead",depends_on={"me:guide":y["revision"]})
        with self.assertRaises(ValueError):
            a.save("platform","Deployment","Vue","release 8")
        a.save("platform","Deployment","Vue","release 8",expected_revision=x["revision"])
        self.assertTrue(a.read("me:guide")["review"])
        self.assertTrue(a.read("me:task")["review"])
        self.assertEqual(a.read("me:platform",True)["previous"][0]["state"],"React")
        with self.assertRaises(ValueError):
            a.forget("platform",x["revision"])
        self.assertEqual(a.forget("platform",a.read("me:platform")["revision"])["removed_versions"],2)
        self.assertEqual(a.read("me:guide")["review"],["missing me:platform"])

    def test_long_index(self):
        for i in range(36):
            self.a.save(f"page-{i}","Only Zebra" if i==0 else f"Page {i}","data","fixture")
        self.assertEqual(self.a.browse(limit=4)["next_offset"],4)
        self.assertEqual(self.a.browse("zebra")["matches"][0]["id"],"me:page-0")
        self.assertEqual(self.a.browse(offset=32)["next_offset"],None)
        self.assertEqual(self.a.browse("unlisted")["total"],0)

    def test_review(self):
        self.a.save("rule","Old","Expired","source",review_on="2020-04-01")
        self.assertTrue(self.a.read("me:rule")["review"])
        with self.assertRaises(ValueError):
            self.a.save("child","Child","Derived","source",depends_on={"me:rule":1})

    def test_mcp(self):
        async def check():
            def client(reader):
                return Client(StdioServerParameters(command=sys.executable,
                    args=[str(Path(__file__).with_name("server.py").resolve()),"--root",self.root.name,
                          "--workspace","pilot","--reader",reader]))
            async with client("alex") as c:
                self.assertLessEqual({"remember","read_page","get_context","search_memory","forget_private"},
                                     {t.name for t in (await c.list_tools()).tools})
                result=await c.call_tool("remember",dict(slug="demo",title="Renewal",state="Meet Thursday",source="Calendar"))
                self.assertFalse(result.is_error, result)
                print("MCP protocol", c.protocol_version)
            async with client("alex") as c:
                idx=await c.read_resource("memory://wiki/index")
                self.assertEqual(json.loads(idx.contents[0].text)["total"],1)
                view=await c.call_tool("get_context",{})
                self.assertIn("Thursday",str(view.content))
                self.assertIn("Thursday",str((await c.read_resource("memory://wiki/pages/me:demo")).contents))
                self.assertIn("resume_work",str(await c.list_prompts()))
            async with client("jamie") as c:
                self.assertNotIn("Thursday",str((await c.call_tool("get_context",{})).content))
                self.assertTrue((await c.call_tool("read_page",{"page_id":"me:demo"})).is_error)
        asyncio.run(check())

if __name__=="__main__":
    unittest.main()
