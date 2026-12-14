"""Draw the blind held-out sample using only mailbox metadata and dev IDs."""

import json
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path

DATA = Path(__file__).resolve().parent
SEED = "terracotta-holdout-v1"
SAMPLE_SIZE = 60


def sample(mailboxes, dev_ids):
    strata = defaultdict(list)
    for mailbox in mailboxes:
        counts = Counter(message["conversationId"] for message in mailbox["value"])
        for thread_id, count in counts.items():
            if thread_id not in dev_ids:
                strata[mailbox["user_id"], "1" if count == 1 else "2+"].append(thread_id)

    population = sum(map(len, strata.values()))
    quotas = {
        stratum: divmod(len(ids) * SAMPLE_SIZE, population)
        for stratum, ids in strata.items()
    }
    remainder = SAMPLE_SIZE - sum(seats for seats, _ in quotas.values())
    extra = set(sorted(quotas, key=lambda k: (-quotas[k][1], k))[:remainder])

    selected = []
    for owner_id, length in sorted(strata):
        stratum = owner_id, length
        count = quotas[stratum][0] + (stratum in extra)
        ranked_ids = sorted(
            strata[stratum],
            key=lambda tid: (sha256(f"{SEED}:{tid}".encode()).digest(), tid),
        )
        selected.extend(
            {"thread_id": tid, "owner_id": owner_id} for tid in ranked_ids[:count]
        )
    return selected


if __name__ == "__main__":
    mailbox = json.loads((DATA / "mailbox.json").read_text())
    dev = json.loads((DATA / "labels_dev.json").read_text())
    dev_ids = {row["thread_id"] for row in dev["labels"]}
    print(json.dumps(sample(mailbox["mailboxes"], dev_ids), indent=2))
