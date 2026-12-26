import importlib
import os
import ssl
import sys
import tempfile
import unittest
from unittest import mock


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EMBEDDED = os.path.join(ROOT, "android", "embedded")
if EMBEDDED not in sys.path:
    sys.path.insert(0, EMBEDDED)

bootstrap = importlib.import_module("pyra_bootstrap")


class AndroidBootstrapTLSTests(unittest.TestCase):
    def test_configures_embedded_ca_for_ssl_default_context(self):
        with tempfile.TemporaryDirectory() as data:
            ca_dir = os.path.join(data, "certifi")
            os.makedirs(ca_dir)
            ca_file = os.path.join(ca_dir, "cacert.pem")
            with open(ca_file, "w", encoding="ascii") as handle:
                handle.write("test CA bundle\n")

            with mock.patch.dict(os.environ, {}, clear=False), \
                 mock.patch.object(ssl, "create_default_context",
                                   return_value=mock.sentinel.context) as create, \
                 mock.patch.object(ssl, "_create_default_https_context", create=True):
                self.assertTrue(bootstrap.configure_ssl(data))
                self.assertEqual(os.environ["SSL_CERT_FILE"], ca_file)
                create.assert_called_once_with(cafile=ca_file)
                ssl._create_default_https_context()
                self.assertEqual(create.call_args_list[-1], mock.call(cafile=ca_file))

    def test_missing_ca_does_not_replace_existing_ssl_configuration(self):
        with tempfile.TemporaryDirectory() as data:
            with mock.patch.dict(os.environ, {"SSL_CERT_FILE": "original-ca"}, clear=False), \
                 mock.patch.object(ssl, "create_default_context") as create:
                self.assertFalse(bootstrap.configure_ssl(data))
                self.assertEqual(os.environ["SSL_CERT_FILE"], "original-ca")
                create.assert_not_called()


if __name__ == "__main__":
    unittest.main()
