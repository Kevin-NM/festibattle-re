import datetime
import ipaddress
import unittest

import make_prizm_cert


def _key():
    from cryptography.hazmat.primitives.asymmetric import ec
    return ec.generate_private_key(ec.SECP256R1())


def _pem(key):
    from cryptography.hazmat.primitives import serialization
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption())


class IssueTest(unittest.TestCase):
    def setUp(self):
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.x509.oid import NameOID
        self.ca_key, self.key = _key(), _key()
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Test CA")])
        self.now = datetime.datetime(2026, 12, 8, tzinfo=datetime.timezone.utc)
        self.ca = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
                   .public_key(self.ca_key.public_key()).serial_number(1)
                   .not_valid_before(self.now - datetime.timedelta(days=1))
                   .not_valid_after(self.now + datetime.timedelta(days=3650))
                   .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
                   .sign(self.ca_key, hashes.SHA256()))
        self.ca_pem = self.ca.public_bytes(serialization.Encoding.PEM)

    def issue(self, addresses):
        return make_prizm_cert.issue(addresses, self.ca_pem, _pem(self.ca_key), _pem(self.key), self.now)

    def test_lists_every_address_and_chains_to_the_ca(self):
        from cryptography import x509
        leaf, ca = x509.load_pem_x509_certificates(self.issue(["192.168.1.114", "100.101.102.103"]))
        self.assertEqual(ca, self.ca)
        names = leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        self.assertEqual(names.get_values_for_type(x509.IPAddress),
                         [ipaddress.IPv4Address("192.168.1.114"), ipaddress.IPv4Address("100.101.102.103")])
        self.assertEqual(leaf.public_key().public_numbers(), self.key.public_key().public_numbers())
        leaf.verify_directly_issued_by(self.ca)
        self.assertEqual(leaf.not_valid_after_utc, self.ca.not_valid_after_utc)
        self.assertFalse(leaf.extensions.get_extension_for_class(x509.BasicConstraints).value.ca)

    def test_rejects_bad_addresses(self):
        for addresses in ([], ["seedbox.example"], ["10.0.0.1", "10.0.0.1"]):
            with self.subTest(addresses=addresses), self.assertRaises(ValueError):
                self.issue(addresses)


if __name__ == "__main__":
    unittest.main()
