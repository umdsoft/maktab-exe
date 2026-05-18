# MAKTAB AGENTI — AI Video Monitoring (Xorazm)

Maktablar uchun AI video monitoring tizimi. RTSP kameralardan yuzlarni
aniqlaydi, onlayn bo'lsa markazga yuboradi, oflayn bo'lsa lokal SFace bilan
tanib navbatga saqlaydi. Davomat **kameralar orqali avtomatik** belgilanadi.

## Tuzilma

| Yo'l | Tavsif |
|------|--------|
| [`school_agent/`](school_agent/) | Asosiy ilova (Python EXE agenti + web sozlamalar UI) |
| `TZ_EXE_Maktab_Agenti.docx` | TZ — EXE Maktab Agenti |
| `TZ_Cluster_Yadrosi.docx` | TZ — Klaster yadrosi |
| `TZ_Maktab_Server_Qism2.docx` | TZ — Maktab server (2-qism) |
| `Claude_Code_Prompt_EXE.docx` | EXE uchun ishlab chiqish prompti |

## Texnologiyalar

- **Detection:** YuNet ONNX · **Recognition:** SFace ONNX (128-o'lchamli)
- **Backend:** Python 3.13, SQLite (WAL), Fernet AES-256 + Windows DPAPI
- **Sozlamalar UI:** Flask + Tailwind + pywebview (bitta `.exe`, oflayn)
- **Xizmat:** Windows Service (pywin32)

## Sozlamalar interfeysi (web)

Classroom-centric ish oqimi: maktab sozlamalari → sinfxonalar → har sinf
ichida kamera/o'quvchi, o'qituvchilar, dars jadvali, kunlik davomat.

```bash
cd school_agent
pip install -r requirements.txt
python run_app.py        # native oynada sozlamalar UI
python -m pytest         # testlar (241 ta)
```

Batafsil: [`school_agent/README.md`](school_agent/README.md)

## Xavfsizlik

`data/agent.key`, `*.db`, `data/photos/`, loglar **commit qilinmaydi**
(`.gitignore`). Vektorlar AES-256 bilan shifrlangan, shaxsiy ma'lumot
(rasm) markazga yuborilmaydi.

---
Xorazm viloyati Raqamlashtirish bo'limi
