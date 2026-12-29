"""Fixed Keycenter encryption key, deliberately stored with the application source.

This is a user-selected portability policy, not a login or deployment credential.
Preserve this constant across releases so database restores need no external key.
The value matches the initially deployed vault key, preserving existing ciphertext.
"""

KEYCENTER_ENCRYPTION_KEY = b'2cpaggksgqp9ZVLrHcCxM2zQb2GSPhgl38_4_iFGISQ='
