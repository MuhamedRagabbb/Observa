"""Print the requirements.lock lines whose distribution is not installed yet (agents image build).

The agents base image already pins the LangChain/LangGraph stack and its neighbours. Installing the whole lock
over it would move those versions, so only the distributions that are missing are installed from the lock.
"""
import re
import sys
from importlib import metadata


def normalise(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


installed = {normalise(d.metadata["Name"]) for d in metadata.distributions()}
for line in open(sys.argv[1], encoding="utf-8"):
    match = re.match(r"([A-Za-z0-9_.-]+)==", line)
    if match and normalise(match.group(1)) not in installed:
        print(line.strip())
