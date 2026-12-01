import unittest

from pr_approver.decide import devops_reason, sync_reason, trusted_author_reason

ENVS = ["production", "staging", "future", "hotfix"]


def pr(head, base, title="x", fork=False):
    return {"headRefName": head, "baseRefName": base, "title": title, "isCrossRepository": fork}


class SyncTests(unittest.TestCase):
    def test_env_to_env_is_sync(self):
        for h, b in [
            ("staging", "production"),
            ("production", "future"),
            ("future", "staging"),
            ("production", "hotfix"),
        ]:
            self.assertTrue(sync_reason(pr(h, b), ENVS), (h, b))

    def test_helper_branch_with_sync_title(self):
        self.assertTrue(
            sync_reason(
                pr("future_sume_sync", "future", "Production to Future Sync (future_sume_sync)"), ENVS
            )
        )
        self.assertTrue(sync_reason(pr("x", "future", "Intermediate sync: staging to future sync"), ENVS))
        self.assertTrue(sync_reason(pr("x", "staging", "Production → Staging"), ENVS))
        self.assertTrue(
            sync_reason(pr("staging", "future_sume_sync", "Intermediate sync: staging to future sync"), ENVS)
        )
        self.assertTrue(
            sync_reason(pr("dev_sync_prod", "staging", "Sync production into staging (LPR hotfix)"), ENVS)
        )
        self.assertTrue(sync_reason(pr("future_sync_staging", "future", "Sync staging with future"), ENVS))

    def test_not_sync(self):
        cases = [
            pr("future_ujjwal_16", "future", "refactor: update OTR fleet category ID"),
            pr("fix-sync-job", "staging", "Fix data sync bug"),  # "sync" alone is not enough
            pr("sync_merge_conflict_resolve", "staging", "Sync merge conflict resolve"),
            pr("staging", "staging"),
            pr("feat_a", "feat_b", "production to staging sync"),  # neither side is an env branch
            pr("x", "future", "merge and sync from telematics to future"),  # only one env named
            pr("x", "production", "Sprint14 Production code sync (prod_sprint14 -> production)"),
            pr("staging", "production", fork=True),  # forks never auto-approve
        ]
        for c in cases:
            self.assertIsNone(sync_reason(c, ENVS), c)
        self.assertIsNone(sync_reason(pr("staging", "production"), []))


if __name__ == "__main__":
    unittest.main()


class TrustedAuthorTests(unittest.TestCase):
    def test_trusted(self):
        p = {"author": {"login": "Trusted-User"}, "isCrossRepository": False}
        self.assertTrue(trusted_author_reason(p, ["trusted-user"]))

    def test_not_trusted(self):
        self.assertIsNone(trusted_author_reason({"author": {"login": "someone"}}, ["trusted-user"]))
        self.assertIsNone(trusted_author_reason({"author": {"login": "trusted-user"}}, []))
        self.assertIsNone(trusted_author_reason({}, ["trusted-user"]))
        fork = {"author": {"login": "trusted-user"}, "isCrossRepository": True}
        self.assertIsNone(trusted_author_reason(fork, ["trusted-user"]))


class DevopsTests(unittest.TestCase):
    A = ["devops-one", "devops-two"]
    P = [".github/**", "**/Dockerfile*", "**/*.tf", "**/docker-compose*.yml"]

    def pr(self, login, fork=False):
        return {"author": {"login": login}, "isCrossRepository": fork}

    def test_devops_change_by_team(self):
        for f in [".github/workflows/ci.yml", "Dockerfile", "api/Dockerfile.prod", "infra/main.tf"]:
            self.assertTrue(devops_reason(self.pr("Devops-One"), [f, "src/a.ts"], self.A, self.P), f)

    def test_not_devops(self):
        self.assertIsNone(devops_reason(self.pr("devops-two"), ["src/a.ts"], self.A, self.P))
        self.assertIsNone(devops_reason(self.pr("someone"), [".github/workflows/ci.yml"], self.A, self.P))
        fork = self.pr("devops-two", fork=True)
        self.assertIsNone(devops_reason(fork, [".github/workflows/ci.yml"], self.A, self.P))
