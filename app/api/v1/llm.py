from fastapi import APIRouter, Depends

from app.config import get_settings
from app.dependencies import get_current_user
from app.llm.groq_provider import list_groq_models
from app.models.user import User
from app.services.encryption import decrypt_secret

router = APIRouter(prefix="/llm", tags=["llm"])
settings = get_settings()


@router.get("/groq/models")
async def groq_models(current_user: User = Depends(get_current_user)):
    api_key = None
    if current_user.default_groq_api_key_encrypted:
        api_key = decrypt_secret(current_user.default_groq_api_key_encrypted)
    elif settings.GROQ_API_KEY:
        api_key = settings.GROQ_API_KEY

    models = await list_groq_models(api_key)
    return {"models": models}
