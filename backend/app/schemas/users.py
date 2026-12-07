from typing import Annotated

from pydantic import BaseModel, EmailStr, Field


class UserLoginRequest(BaseModel):
    email: Annotated[EmailStr, Field(max_length=254)]
    password: Annotated[str, Field(min_length=1, max_length=128)]


class UserRegisterRequest(UserLoginRequest):
    password: Annotated[str, Field(min_length=8, max_length=128)]


class UserInfoResponse(BaseModel):
    id: str
    email: str


class UserAuthResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
