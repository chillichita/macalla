"""The Redis keys of a voice message, shared by the API and the worker; the user id keeps users apart."""


def audio_key(user_id: int, voice_id: str) -> str:
    return f"macalla:voice:audio:{user_id}:{voice_id}"


def result_key(user_id: int, voice_id: str) -> str:
    return f"macalla:voice:result:{user_id}:{voice_id}"
