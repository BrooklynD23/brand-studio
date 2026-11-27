"""Write a task, claim it, render a 4:5 post, finish it, and send it through stage 1 + stage 2 critique.

Run: .venv/bin/python -m studio run studio/examples/critique_post.py
The result is the routed task file: tasks/passed/, a rework task in tasks/inbox/, or tasks/human/.
"""
INPUTS = {
    "task_id": "T-901",
    "pkg": "demo",
    "role": "brand",
    "photo": "sources/photo.jpg",  # non-Adobe photo; Adobe-touched assets go to human review instead
    "headline": "Three two-layer boards, built by students",
    "profile": "fixtures/profile_digital.json",
    "adobe_touched": False,  # True sends the task to tasks/human/ with stage 1 hints; stage 2 is never called
}


def main(api):
    tid = INPUTS["task_id"]
    out_dir = f"runs/work/{tid}"  # render outputs must stay under runs/
    api.tasks.write(task={"id": tid, "role": INPUTS["role"], "pkg": INPUTS["pkg"], "round": 1,
                          "inputs": {"headline": INPUTS["headline"], "format": "post"},
                          "output_dir": out_dir, "adobe_touched": INPUTS["adobe_touched"]})
    task = api.tasks.claim(name=f"{tid}.json")["task"]
    if task is None:
        raise RuntimeError(f"{tid} was claimed by another worker")
    post = api.render.post(photo=INPUTS["photo"], headline=INPUTS["headline"],
                           out=f"{out_dir}/post.png", profile=INPUTS["profile"])["path"]
    api.tasks.finish(name=f"{tid}.json", result={"post": post})
    return api.critique.run(task_id=tid, profile=INPUTS["profile"], image=post, text=INPUTS["headline"])
