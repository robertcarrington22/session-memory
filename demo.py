"""Synthetic scenario. Everything is discarded at exit."""
from tempfile import TemporaryDirectory
from memory import Memory

def run(root):
    lead=Memory("demo","lead",root)
    alex=Memory("demo","alex",root)
    jamie=Memory("demo","jamie",root)
    policy=lead.save("refund-window","Refund policy","Standard orders qualify for 30 days.",
                     "Policy 14, revision A",team=True)
    lead.save("case-41","Case 41 | Order placed 24 days ago",
              "The order falls inside the original policy window. No action has been taken.",
              "Case 41, handoff from Alex",kind="handoff",next_step="Confirm order eligibility before issuing credit.",
              depends_on={"team:refund-window":policy["revision"]},team=True)
    alex.save("style","My writing style","Prefer a terse response.","Private preference",kind="preference")
    lead.save("shipping","Shipping","Next business day.","Shipping manual",team=True)
    print("1. Jamie opens a new session with no previous chat.")
    for item in jamie.browse()["matches"]:
        print(f"   {item['title']}  |  {item['summary']}")
    lead.save("refund-window","Refund policy","New orders now qualify for 14 days. Prior purchases need a date check.",
              "Policy 14, revision B",expected_revision=policy["revision"],team=True)
    print("\n2. A policy revision arrives. Jamie opens another session.")
    fresh=Memory("demo","jamie",root)
    for item in fresh.browse()["matches"]:
        if item["review"]:
            print("   Review",item["title"],"|",", ".join(item["review"]))
            print("  ",item["next_step"])
        else:
            print("   Current",item["title"],"|",item["summary"])
    assert fresh.read("team:case-41")["review"] == ["changed team:refund-window"]
    assert not fresh.read("team:shipping")["review"]
    assert fresh.browse("terse")["total"]==0
    print("\n3. Alex's private preference stayed private. No customer action was taken.")

if __name__=="__main__":
    with TemporaryDirectory() as folder:
        run(folder)
