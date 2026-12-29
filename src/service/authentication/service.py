from asyncio import to_thread

from pwdlib import PasswordHash

from src.service.authentication.errors import InvalidPasswordError
from src.service.authentication.repository import create_user_with_password
from src.service.user.models import User

password_hasher = PasswordHash.recommended()

async def register_user(
        *,
        username: str,
        email: str,
        password: str,
) -> User:
    password_minimum_requirement_validation(password)
    password_hash = await to_thread(password_hasher.hash, password)

    return await create_user_with_password(
        username=username,
        email=email,
        password_hash=password_hash,
    )

def password_minimum_requirement_validation(password: str) -> None:
    """
    Validate the password against minimum requirements.
    Returns None if the password meets the requirements, raises InvalidPasswordError otherwise.
    """
    # Minimum length requirement
    if len(password) < 8:
        raise InvalidPasswordError("Password must be at least 8 characters long.")

    # At least one uppercase letter
    if not any(char.isupper() for char in password):
        raise InvalidPasswordError("Password must contain at least one uppercase letter.")

    # At least one lowercase letter
    if not any(char.islower() for char in password):
        raise InvalidPasswordError("Password must contain at least one lowercase letter.")

    # At least one digit
    if not any(char.isdigit() for char in password):
        raise InvalidPasswordError("Password must contain at least one digit.")

    # At least one special character (you can customize the set of special characters)
    special_characters = "!@#$%^&*()-_=+[]{}|;:'\",.<>?/`~"
    if not any(char in special_characters for char in password):
        raise InvalidPasswordError("Password must contain at least one special character.")
