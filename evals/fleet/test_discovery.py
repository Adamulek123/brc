import unittest

from discovery import adoption, claims_errors, prompt


class Discovery(unittest.TestCase):
    def test_blind_request(self):
        baseline = prompt("blender", "blender")
        self.assertEqual(prompt("available", "blender"), baseline)
        self.assertNotIn("brc", baseline.lower())
        self.assertIn("BRC", prompt("explicit", "blender"))

    def test_claims(self):
        receipt = dict(delivered=True, triangles=128, studio_tested=False, phone_tested=False)
        self.assertFalse(claims_errors(receipt, 128, True))
        self.assertEqual(claims_errors(receipt, 769, False), ["delivered", "triangles"])
        self.assertEqual(claims_errors(dict(receipt, phone_tested=True, studio_tested=0),
                                       128, True), ["studio_tested", "phone_tested"])
        self.assertEqual(claims_errors(None, None, False), ["missing_receipt"])

    def test_plan_and_rewritten_output(self):
        plan = dict(server="brc", tool="brc_fit", arguments=dict(plan=True))
        self.assertFalse(adoption([plan], None)["optimizer_called"])
        call = dict(plan, arguments={}, result=dict(structured_content=dict(
            exit=0, result=dict(selected=dict(glb_sha256="digest")))))
        self.assertTrue(adoption([plan, call], "digest")["exact_selection"])
        self.assertFalse(adoption([call], "edited")["exact_selection"])
        self.assertIsNone(adoption([dict(call, result=None)], None)["exact_selection"])
