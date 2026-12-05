"""Open a replica session on one image and record three edits, each with the agent and a reason.

Run: .venv/bin/python -m studio run studio/examples/record_edits.py
"""
INPUTS = {
    "image": "sources/photo.jpg",  # project-relative path of a non-Adobe image
    "session": "demo-edits",
    "agent": "asset-editor",
}


def main(api):
    s = INPUTS["session"]
    api.replica.new(image=INPUTS["image"], session=s)
    api.replica.step(session=s, op="exposure", value=0.3, agent=INPUTS["agent"],
                     reason="subject is underexposed; lift midtones")
    api.replica.step(session=s, op="contrast", value=12, agent=INPUTS["agent"],
                     reason="restore depth after the exposure lift")
    return api.replica.step(session=s, op="crop", value=[0.05, 0.0, 0.95, 1.0], agent=INPUTS["agent"],
                            reason="trim dead space at the edges")
