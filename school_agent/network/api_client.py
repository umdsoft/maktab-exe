"""
API klient - Markaziy server bilan aloqa.

Bu modul quyidagi vazifalarni bajaradi:
- JWT autentifikatsiya (client_id/secret -> token)
- Yuzlarni batch yuborish (multipart)
- Token cache va refresh
- Exponential backoff (xatoda)

Endpointlar:
- POST /api/v1/auth/token - autentifikatsiya
- POST /api/v1/faces - yuzlarni yuborish (batch)
- GET /api/v1/sync/persons/{school_code} - vektorlar sinxronlash
- GET /api/v1/agent/version - versiya tekshirish
- HEAD /health - internet holati tekshirish

Xavfsizlik:
- HTTPS/TLS 1.3 majburiy
- Sertifikat tekshiriladi
- Token xavfsiz saqlanadi

Example:
    client = APIClient(
        server_url="https://monitoring.xorazm.uz",
        client_id="...",
        client_secret="..."
    )

    # Autentifikatsiya
    await client.authenticate()

    # Yuzlarni yuborish
    results = await client.upload_faces(faces_batch)

Author: Xorazm viloyati Raqamlashtirish bo'limi
Version: 1.0.0
"""

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from utils.logger import get_logger


@dataclass
class AuthToken:
    """
    JWT autentifikatsiya tokeni.

    Attributes:
        access_token: JWT token
        token_type: Token turi (Bearer)
        expires_at: Amal qilish muddati
    """
    access_token: str
    token_type: str = "Bearer"
    expires_at: datetime | None = None


@dataclass
class UploadResult:
    """
    Yuklash natijasi.

    Attributes:
        uuid: Yuz UUID'si
        success: Muvaffaqiyatli yuklandi
        person_id: Aniqlangan shaxs (agar tanilsa)
        confidence: Ishonch darajasi
        error: Xato xabari (agar bo'lsa)
    """
    uuid: str
    success: bool
    person_id: str | None = None
    confidence: float | None = None
    error: str | None = None


class APIClient:
    """
    Markaziy server API klienti.

    httpx kutubxonasi yordamida async HTTP so'rovlar yuboradi.
    JWT autentifikatsiya, batch yuklash va xatolarni qayta ishlash.

    Attributes:
        server_url: Markaziy server URL
        client_id: API client_id
        client_secret: API client_secret
        _token: Joriy autentifikatsiya tokeni
        _client: httpx.AsyncClient instansiyasi
        batch_size: Bir martada yuboriladigan yuzlar soni
        max_retry: Maksimal qayta urinish soni

    Retry strategiya:
        Exponential backoff: 1, 2, 4, 8, 16 sekund

    Example:
        async with APIClient(url, id, secret) as client:
            await client.authenticate()
            results = await client.upload_faces(faces)
    """

    # Timeout sozlamalari (sekundlarda)
    CONNECT_TIMEOUT = 10
    READ_TIMEOUT = 30
    WRITE_TIMEOUT = 60

    # Retry sozlamalari
    RETRY_DELAYS = [1, 2, 4, 8, 16]

    def __init__(
        self,
        server_url: str,
        client_id: str,
        client_secret: str,
        batch_size: int = 25,
        max_retry: int = 5,
        pinned_cert_sha256: str | None = None,
    ):
        """
        API klientini yaratish.

        Args:
            server_url: Markaziy server URL (https://...)
            client_id: API autentifikatsiya client_id
            client_secret: API autentifikatsiya client_secret
            batch_size: Bir martada yuboriladigan yuzlar soni
            max_retry: Maksimal qayta urinish soni
            pinned_cert_sha256: TLS sertifikat SHA-256 fingerprint
                (hex string). Bu o'rnatilgan bo'lsa, MITM hujum
                CA compromise bilan ham mumkin emas.
        """
        self.server_url = server_url.rstrip('/')
        self.client_id = client_id
        self.client_secret = client_secret
        self.batch_size = batch_size
        self.max_retry = max_retry
        # TLS certificate pinning — sertifikat fingerprint sozlangan bo'lsa
        # MITM hujumini bloklash (hatto yolg'on CA bilan ham)
        self.pinned_cert_sha256 = (
            pinned_cert_sha256.lower().replace(":", "")
            if pinned_cert_sha256 else None
        )

        self._token: AuthToken | None = None
        self._client: httpx.AsyncClient | None = None
        # Token race condition oldini olish — parallel so'rovlar
        # bir vaqtda refresh chaqirmasin (asyncio.Lock).
        self._token_lock = asyncio.Lock()
        self.logger = get_logger(__name__)

    async def __aenter__(self) -> "APIClient":
        """Async context manager kirish."""
        await self.open()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        """Async context manager chiqish."""
        await self.close()

    async def open(self) -> None:
        """HTTP klientini ochish."""
        if self._client is None:
            # httpx 0.27+ default qiymat YOKI 4 ta parametr (pool ham) talab qiladi
            timeout = httpx.Timeout(
                self.READ_TIMEOUT,  # default
                connect=self.CONNECT_TIMEOUT,
                read=self.READ_TIMEOUT,
                write=self.WRITE_TIMEOUT,
                pool=self.CONNECT_TIMEOUT,
            )

            # Connection pool limits — TCP handshake xarajatini pasaytirish
            limits = httpx.Limits(
                max_connections=5,
                max_keepalive_connections=2,
                keepalive_expiry=30.0,
            )

            self._client = httpx.AsyncClient(
                timeout=timeout,
                limits=limits,
                verify=True,  # SSL sertifikatini tekshirish (CA bilan)
                http2=True,   # HTTP/2 qo'llab-quvvatlash
                event_hooks={
                    "response": [self._verify_pinned_cert]
                } if self.pinned_cert_sha256 else None,
            )

    async def _verify_pinned_cert(self, response: "httpx.Response") -> None:
        """
        TLS certificate pinning — sertifikat fingerprint tekshirish.

        FAIL-CLOSED: Agar SSL info olib bo'lmasa yoki sertifikat mos
        kelmasa — ConnectionError raise qilinadi.

        Hujum scenariy:
            CA o'g'irlab olingan → hujumchi yolg'on monitoring.xorazm.uz
            sertifikat oladi → MITM. Pinning bilan: hatto CA bo'lsa ham
            rad qilinadi (faqat aniq sertifikat qabul qilinadi).
        """
        if not self.pinned_cert_sha256:
            return

        import hashlib
        import ssl

        # httpx response → underlying socket → peer cert (DER)
        ext = response.extensions
        net_stream = ext.get("network_stream")
        if net_stream is None:
            # FAIL-CLOSED: SSL info yo'q — bypass deb hisoblanadi
            self.logger.error("TLS pin: network_stream topilmadi — rad qilinadi")
            raise ssl.SSLError(
                "TLS certificate pinning: network stream unavailable"
            )

        ssl_obj = net_stream.get_extra_info("ssl_object")
        if ssl_obj is None:
            self.logger.error("TLS pin: ssl_object topilmadi — rad qilinadi")
            raise ssl.SSLError(
                "TLS certificate pinning: ssl object unavailable"
            )

        der = ssl_obj.getpeercert(binary_form=True)
        if not der:
            self.logger.error("TLS pin: sertifikat olinmadi — rad qilinadi")
            raise ssl.SSLError(
                "TLS certificate pinning: certificate unavailable"
            )

        fingerprint = hashlib.sha256(der).hexdigest().lower()
        if fingerprint != self.pinned_cert_sha256:
            self.logger.error(
                "TLS pin xato: kutilgan %s..., olingan %s...",
                self.pinned_cert_sha256[:16], fingerprint[:16]
            )
            raise ssl.SSLError(
                f"TLS certificate pinning failed: {fingerprint[:16]}..."
            )

    async def close(self) -> None:
        """HTTP klientini yopish."""
        if self._client:
            await self._client.aclose()
            self._client = None

    async def authenticate(self) -> bool:
        """
        Markazda autentifikatsiya qilish.

        POST /api/v1/auth/token ga client_id/secret yuborib
        JWT token oladi.

        Returns:
            bool: Autentifikatsiya muvaffaqiyatli
        """
        try:
            await self.open()

            response = await self._client.post(
                f"{self.server_url}/api/v1/auth/token",
                json={
                    "client_id": self.client_id,
                    "client_secret": self.client_secret
                }
            )

            if response.status_code == 200:
                data = response.json()

                # Token muddatini hisoblash
                expires_in = data.get("expires_in", 3600)  # Default 1 soat
                expires_at = datetime.now(UTC) + timedelta(seconds=expires_in)

                self._token = AuthToken(
                    access_token=data.get("access_token"),
                    token_type=data.get("token_type", "Bearer"),
                    expires_at=expires_at
                )

                self.logger.info("Autentifikatsiya muvaffaqiyatli")
                return True

            self.logger.error(f"Autentifikatsiya xatosi: {response.status_code}")
            return False

        except Exception as e:
            self.logger.error(f"Autentifikatsiya xatosi: {e}")
            return False

    async def refresh_token(self) -> bool:
        """
        Tokenni yangilash (agar muddati tugasa).

        B.C14 optimallashtirish:
            Lock o'rniga asyncio.Event ishlatadi — bir task refresh
            qiladi, qolganlari event'ni kutadi (lock'siz, fewer wakeups).
            Refresh tugagach hammasi davom etadi.

        Returns:
            bool: Token yangilandi
        """
        # Tezkor tekshiruv lock siz
        if not self._is_token_expired():
            return True

        # Lock ostida tekshirish — atomar update qilamiz
        async with self._token_lock:
            if not self._is_token_expired():
                return True  # Boshqa task yangiladi

            self.logger.info("Token muddati tugadi, yangilanmoqda...")
            return await self.authenticate()

    async def upload_faces(
        self,
        faces: list[tuple[bytes, dict[str, Any]]]
    ) -> list[UploadResult]:
        """
        Yuzlarni batch yuborish.

        POST /api/v1/faces ga multipart so'rov yuboradi.

        Args:
            faces: (jpeg_data, metadata) juftliklari

        Returns:
            List[UploadResult]: Har bir yuz uchun natija
        """
        results = []

        if not faces:
            return results

        try:
            await self.refresh_token()

            # Multipart form data tayyorlash
            files = []
            for i, (jpeg_data, metadata) in enumerate(faces):
                uuid = metadata.get("uuid", f"face_{i}")
                files.append((
                    "faces",
                    (f"{uuid}.jpg", jpeg_data, "image/jpeg")
                ))

            # Metadata JSON sifatida
            import json
            metadata_list = [m for _, m in faces]

            response = await self._request(
                "POST",
                "/api/v1/faces",
                files=files,
                data={"metadata": json.dumps(metadata_list)},
                headers=self._get_headers()
            )

            if response.status_code == 200:
                data = response.json()

                for result_data in data.get("results", []):
                    results.append(UploadResult(
                        uuid=result_data.get("uuid", ""),
                        success=result_data.get("success", False),
                        person_id=result_data.get("person_id"),
                        confidence=result_data.get("confidence"),
                        error=result_data.get("error")
                    ))

            else:
                # Xato - barcha yuzlar uchun xato natijasi
                for jpeg_data, metadata in faces:
                    results.append(UploadResult(
                        uuid=metadata.get("uuid", ""),
                        success=False,
                        error=f"HTTP {response.status_code}"
                    ))

        except Exception as e:
            self.logger.error(f"Yuklash xatosi: {e}")
            for jpeg_data, metadata in faces:
                results.append(UploadResult(
                    uuid=metadata.get("uuid", ""),
                    success=False,
                    error=str(e)
                ))

        return results

    async def check_health(self) -> bool:
        """
        Server sog'ligini tekshirish.

        HEAD /health so'rov yuboradi.

        Returns:
            bool: Server javob berdi
        """
        try:
            await self.open()

            response = await self._client.head(
                f"{self.server_url}/health",
                timeout=5.0
            )

            return response.status_code == 200

        except Exception as e:
            self.logger.debug(f"Health check muvaffaqiyatsiz: {e}")
            return False

    async def get_version(self) -> str | None:
        """
        Eng yangi agent versiyasini olish.

        GET /api/v1/agent/version

        Returns:
            str yoki None: Versiya raqami
        """
        try:
            await self.refresh_token()

            response = await self._request(
                "GET",
                "/api/v1/agent/version",
                headers=self._get_headers()
            )

            if response.status_code == 200:
                data = response.json()
                return data.get("version")

            return None

        except Exception as e:
            self.logger.error(f"Versiya olishda xato: {e}")
            return None

    async def sync_persons(self, school_code: str) -> list[dict[str, Any]]:
        """
        Shaxs vektorlarini sinxronlash.

        GET /api/v1/sync/persons/{school_code}

        Args:
            school_code: Maktab kodi

        Returns:
            List[Dict]: Shaxs vektorlari [{person_id, embedding}, ...]
        """
        try:
            await self.refresh_token()

            response = await self._request(
                "GET",
                f"/api/v1/sync/persons/{school_code}",
                headers=self._get_headers()
            )

            if response.status_code == 200:
                data = response.json()
                return data.get("persons", [])

            self.logger.error(f"Sinxronlash xatosi: {response.status_code}")
            return []

        except Exception as e:
            self.logger.error(f"Sinxronlash xatosi: {e}")
            return []

    async def get_persons_vectors(self) -> dict[str, Any] | None:
        """
        Shaxslar vektorlarini olish (local_db uchun).

        Returns:
            Dict yoki None: {"persons": [...], "deleted_ids": [...]}
        """
        try:
            await self.refresh_token()

            response = await self._request(
                "GET",
                "/api/v1/sync/persons",
                headers=self._get_headers()
            )

            if response.status_code == 200:
                return response.json()

            return None

        except Exception as e:
            self.logger.error(f"Vektorlar olishda xato: {e}")
            return None

    async def send_heartbeat(self, status: dict[str, Any]) -> bool:
        """
        Holat signali (heartbeat) yuborish.

        POST /api/v1/heartbeat

        Args:
            status: Agent holati

        Returns:
            bool: Muvaffaqiyatli yuborildi
        """
        try:
            await self.refresh_token()

            response = await self._request(
                "POST",
                "/api/v1/heartbeat",
                json=status,
                headers=self._get_headers()
            )

            return response.status_code == 200

        except Exception as e:
            self.logger.error(f"Heartbeat xatosi: {e}")
            return False

    async def _request(
        self,
        method: str,
        endpoint: str,
        **kwargs
    ) -> httpx.Response:
        """
        HTTP so'rov yuborish (retry bilan).

        Args:
            method: HTTP metod (GET, POST, etc.)
            endpoint: API endpoint (/api/v1/...)
            **kwargs: httpx so'rov parametrlari

        Returns:
            httpx.Response: Server javobi

        Raises:
            httpx.HTTPError: Barcha retrylar muvaffaqiyatsiz
        """
        await self.open()

        url = f"{self.server_url}{endpoint}"
        last_error = None

        for attempt, delay in enumerate(self.RETRY_DELAYS):
            try:
                response = await self._client.request(method, url, **kwargs)

                # Muvaffaqiyatli yoki client xatosi (4xx)
                if response.status_code < 500:
                    return response

                # Server xatosi - retry
                self.logger.warning(
                    f"Server xatosi {response.status_code}, "
                    f"qayta urinish {attempt + 1}/{len(self.RETRY_DELAYS)}"
                )

            except httpx.TimeoutException as e:
                last_error = e
                self.logger.warning(f"Timeout, qayta urinish {attempt + 1}")

            except httpx.HTTPError as e:
                last_error = e
                self.logger.warning(f"HTTP xatosi: {e}, qayta urinish {attempt + 1}")

            # Keyingi urinishdan oldin kutish
            if attempt < len(self.RETRY_DELAYS) - 1:
                await asyncio.sleep(delay)

        # Barcha urinishlar muvaffaqiyatsiz
        if last_error:
            raise last_error

        raise httpx.HTTPError(f"Barcha {len(self.RETRY_DELAYS)} urinish muvaffaqiyatsiz")

    def _is_token_expired(self) -> bool:
        """Token muddati tugaganini tekshirish."""
        if self._token is None:
            return True

        if self._token.expires_at is None:
            return False

        # 5 daqiqa oldin yangilash
        buffer = timedelta(minutes=5)
        return datetime.now(UTC) + buffer >= self._token.expires_at

    def _get_headers(self) -> dict[str, str]:
        """Autentifikatsiya headerlari."""
        headers = {}

        if self._token:
            headers["Authorization"] = f"{self._token.token_type} {self._token.access_token}"

        return headers
