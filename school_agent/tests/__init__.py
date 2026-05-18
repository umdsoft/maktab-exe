"""
Tests moduli - pytest unit va integratsiya testlari.

Test turlari:
- Unit: quality_filter, cropper, config_manager, crypto, local_queue
- Integratsiya: connector, api_client, sync_manager
- Offline ssenariy: internet uzilgan/tiklangan holatlar
- Yuk testi: 8 kamera, 7 kun simulyatsiya

Ishga tushirish:
    pytest tests/ -v
    pytest tests/ -v --cov=school_agent
    pytest tests/test_quality_filter.py -v
"""
