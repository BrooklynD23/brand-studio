"""Open a replica session and append the edits from a Lightroom XMP sidecar (or an image with embedded XMP).

Run: .venv/bin/python -m studio run studio/examples/import_lightroom.py
XMP fields are untrusted data: the importer validates every value and skips what the replica cannot reproduce.
"""
INPUTS = {
    "image": "sources/photo.jpg",
    "xmp": "fixtures/xmp/globals.xmp",  # .xmp sidecar, or a JPEG exported with XMP metadata
    "session": "demo-lightroom",
}


def main(api):
    api.replica.new(image=INPUTS["image"], session=INPUTS["session"])
    return api.replica.import_xmp(session=INPUTS["session"], xmp=INPUTS["xmp"])
