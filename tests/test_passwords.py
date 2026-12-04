from hysp_mail.auth.passwords import get_password_hash, verify_password


def test_hash_and_verify():
    h = get_password_hash("Secret1!")
    assert verify_password("Secret1!", h)
    assert not verify_password("wrong", h)
