"""
LLM Service - Google Gemini API integration.
Keeps the existing {"answer": "..."} interface so analyzer.py and Chatbot
continue to work without changing the frontend/API contract.
"""

import asyncio
import os
from typing import Dict

import httpx
from fastapi import HTTPException


class LLMService:
    """Service for interacting with Google Gemini API."""

    def __init__(self):
        self.api_key = (os.getenv("GOOGLE_API_KEY") or "").strip()
        if not self.api_key:
            raise ValueError("GOOGLE_API_KEY environment variable is required")

        self.model = os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip()
        self.base_url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.model}:generateContent"
        )
        self.max_tokens = 4000
        self.temperature = 0.1

    async def generate_analysis(
        self,
        system_prompt: str,
        user_prompt: str,
        max_retries: int = 2
    ) -> Dict:
        headers = {
            "x-goog-api-key": self.api_key,
            "Content-Type": "application/json",
        }

        payload = {
            "systemInstruction": {
                "parts": [{"text": system_prompt}]
            },
            "contents": [{
                "role": "user",
                "parts": [{"text": user_prompt}]
            }],
            "generationConfig": {
                "temperature": self.temperature,
                "maxOutputTokens": self.max_tokens,
            },
        }

        timeout = httpx.Timeout(75.0, connect=15.0)

        async with httpx.AsyncClient(timeout=timeout) as client:
            for attempt in range(max_retries + 1):
                try:
                    response = await client.post(
                        self.base_url,
                        headers=headers,
                        json=payload,
                    )

                    if response.status_code == 429 or response.status_code >= 500:
                        if attempt < max_retries:
                            retry_after = response.headers.get("retry-after")
                            try:
                                delay = float(retry_after) if retry_after else 2 ** (attempt + 1)
                            except ValueError:
                                delay = 2 ** (attempt + 1)
                            await asyncio.sleep(min(delay, 20))
                            continue

                    response.raise_for_status()
                    data = response.json()

                    candidates = data.get("candidates") or []
                    if not candidates:
                        block_reason = data.get("promptFeedback", {}).get("blockReason")
                        raise HTTPException(
                            status_code=502,
                            detail=f"Gemini returned no candidate. Block reason: {block_reason or 'not provided'}"
                        )

                    candidate = candidates[0]
                    parts = candidate.get("content", {}).get("parts", [])
                    generated_text = "\n".join(
                        part.get("text", "") for part in parts if part.get("text")
                    ).strip()

                    if not generated_text:
                        finish_reason = candidate.get("finishReason", "unknown")
                        raise HTTPException(
                            status_code=502,
                            detail=f"Gemini returned empty content (finish reason: {finish_reason})."
                        )

                    # Preserve the interface expected by analyzer.py and /api/chat.
                    # analyzer.py parses this text as JSON; chat returns it as plain text.
                    return {"answer": generated_text}

                except httpx.HTTPStatusError as exc:
                    status = exc.response.status_code
                    try:
                        provider_message = exc.response.json().get("error", {}).get("message", "")
                    except Exception:
                        provider_message = exc.response.text[:500]

                    if status == 400:
                        raise HTTPException(
                            status_code=502,
                            detail=f"Gemini rejected the request: {provider_message or 'Check model and request configuration.'}"
                        )
                    if status in (401, 403):
                        raise HTTPException(
                            status_code=502,
                            detail="Gemini API key is invalid, restricted, or does not have API access. Check GOOGLE_API_KEY."
                        )
                    if status == 429:
                        raise HTTPException(
                            status_code=429,
                            detail=f"Gemini quota/rate limit reached: {provider_message or 'Try again later or check your AI Studio limits.'}"
                        )
                    raise HTTPException(
                        status_code=502,
                        detail=f"Gemini API returned HTTP {status}: {provider_message or 'Unknown provider error'}"
                    )

                except httpx.TimeoutException:
                    if attempt < max_retries:
                        await asyncio.sleep(2 ** attempt)
                        continue
                    raise HTTPException(
                        status_code=504,
                        detail="Gemini request timed out. Try a smaller repository or retry."
                    )

                except httpx.RequestError as exc:
                    if attempt < max_retries:
                        await asyncio.sleep(2 ** attempt)
                        continue
                    raise HTTPException(
                        status_code=502,
                        detail=f"Could not connect to Gemini API: {str(exc)}"
                    )

        raise HTTPException(status_code=502, detail="Gemini request failed after retries.")

    def validate_response_structure(self, response: Dict) -> bool:
        if not isinstance(response, dict):
            raise HTTPException(status_code=500, detail="LLM response must be a JSON object.")

        required_keys = [
            "explanation",
            "resume_bullets",
            "viva_questions",
            "interview_qa",
        ]
        for key in required_keys:
            if key not in response:
                raise HTTPException(
                    status_code=500,
                    detail=f"LLM response missing required field: {key}",
                )

        explanation = response["explanation"]
        if not isinstance(explanation, dict):
            raise HTTPException(status_code=500, detail="Explanation must be a JSON object.")

        explanation_fields = [
            "overview", "key_features", "tech_stack",
            "architecture", "challenges_solved", "impact",
        ]
        for field in explanation_fields:
            if field not in explanation:
                raise HTTPException(
                    status_code=500,
                    detail=f"Explanation missing required field: {field}",
                )

        for key in ("resume_bullets", "viva_questions", "interview_qa"):
            if not isinstance(response[key], list) or not response[key]:
                raise HTTPException(
                    status_code=500,
                    detail=f"{key} must be a non-empty list",
                )

        return True
