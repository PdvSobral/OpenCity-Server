from pathlib import Path

from cryptography.hazmat.primitives import serialization
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from app.crypto import generate_private_key


class Command(BaseCommand):
    help = "Create the server RSA key pair used by the RSA layer (RSA_PRIVATE_KEY_PATH)."

    def add_arguments(self, parser):
        parser.add_argument('--bits', type=int, default=3072, help='Key size (default 3072).')
        parser.add_argument('--force', action='store_true',
                            help='Replace an existing key. Every client must then fetch the new public key.')

    def handle(self, *args, **options):
        private_path = Path(settings.RSA_PRIVATE_KEY_PATH)
        public_path = private_path.with_name(private_path.stem.replace('private', 'public') + '.pem')
        if private_path.exists() and not options['force']:
            raise CommandError(f'{private_path} already exists. Use --force to replace it.')
        if options['bits'] < 2048:
            raise CommandError('Use at least 2048 bits.')

        key = generate_private_key(options['bits'])
        private_path.parent.mkdir(parents=True, exist_ok=True)
        private_path.write_bytes(key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ))
        public_path.write_bytes(key.public_key().public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        ))
        self.stdout.write(self.style.SUCCESS(f'Private key: {private_path}\nPublic key:  {public_path}'))
        self.stdout.write(self.style.WARNING('Never commit the private key (secrets/rsa/ is in .gitignore).'))
