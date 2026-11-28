"""The read side of the HR portal (contract decisions 30 and 31).

Every portal page reads through these functions, never from raw tables in the browser.
Each function takes the workspace and the viewer, decides what that viewer may see, and
returns plain data. The web layer masks every response once more before it leaves.
Nothing here writes: the HR database and the agent database are opened read-only.
"""
