/**
 * Maktab Agenti - Frontend yordamchilari.
 *
 * API   - REST so'rovlar (fetch wrapper)
 * Modal - dinamik forma dialogi
 * Toast - bildirishnomalar
 */

// ============ API ============
const API = {
    async _req(method, url, body) {
        const opts = { method, headers: { 'Content-Type': 'application/json' } };
        if (body) opts.body = JSON.stringify(body);
        const res = await fetch(url, opts);
        let data = {};
        try { data = await res.json(); } catch (e) { /* bo'sh javob */ }
        if (!res.ok || data.success === false) {
            const msg = (data && data.error) || ('Xato: HTTP ' + res.status);
            Toast.err(msg);
            throw new Error(msg);
        }
        return data;
    },
    get(url)        { return this._req('GET', url); },
    post(url, body) { return this._req('POST', url, body); },
    put(url, body)  { return this._req('PUT', url, body); },
    del(url)        { return this._req('DELETE', url); },

    async upload(url, file, field) {
        const fd = new FormData();
        fd.append(field || 'photo', file);
        const res = await fetch(url, { method: 'POST', body: fd });
        let data = {};
        try { data = await res.json(); } catch (e) { /* bo'sh */ }
        if (!res.ok || data.success === false) {
            const msg = (data && data.error) || ('Xato: HTTP ' + res.status);
            Toast.err(msg);
            throw new Error(msg);
        }
        return data;
    },
};

// ============ Toast ============
const Toast = {
    _show(message, kind) {
        const colors = {
            ok:  'bg-emerald-600',
            err: 'bg-red-600',
            info:'bg-slate-800',
        };
        const el = document.createElement('div');
        el.className =
            'px-4 py-3 rounded-xl text-white text-sm shadow-lg ' +
            (colors[kind] || colors.info) +
            ' transition transform translate-y-2 opacity-0';
        el.textContent = message;
        document.getElementById('toast').appendChild(el);
        requestAnimationFrame(() => {
            el.classList.remove('translate-y-2', 'opacity-0');
        });
        setTimeout(() => {
            el.classList.add('opacity-0');
            setTimeout(() => el.remove(), 300);
        }, 3000);
    },
    ok(m)   { this._show(m, 'ok'); },
    err(m)  { this._show(m, 'err'); },
    info(m) { this._show(m, 'info'); },
};

// ============ Modal ============
const Modal = {
    _onSubmit: null,
    _optional: [],

    open(title, fields, onSubmit, optionalNames) {
        this._onSubmit = onSubmit;
        this._optional = optionalNames || [];
        document.getElementById('modal-title').textContent = title;

        const form = document.getElementById('modal-form');
        form.innerHTML = '';
        fields.forEach(f => {
            const wrap = document.createElement('div');

            const label = document.createElement('label');
            label.className = 'block text-sm font-medium text-slate-700 mb-1';
            label.textContent = f.label;
            wrap.appendChild(label);

            if (f.type === 'file') {
                wrap.appendChild(this._buildUploader(f));
            } else if (f.type === 'select') {
                const sel = document.createElement('select');
                sel.name = f.name;
                sel.className =
                    'w-full px-3 py-2 rounded-lg border border-slate-300 ' +
                    'text-sm bg-white focus:outline-none focus:ring-2 ' +
                    'focus:ring-brand-500 focus:border-brand-500';
                (f.options || []).forEach(opt => {
                    const o = document.createElement('option');
                    const val = (typeof opt === 'object') ? opt.value : opt;
                    const lbl = (typeof opt === 'object') ? opt.label : opt;
                    o.value = val;
                    o.textContent = lbl;
                    if (val === f.value) o.selected = true;
                    sel.appendChild(o);
                });
                wrap.appendChild(sel);
            } else {
                const input = document.createElement('input');
                input.name = f.name;
                input.type = (f.type === 'tel') ? 'tel' : (f.type || 'text');
                input.value = f.value != null ? f.value : '';
                if (f.placeholder) input.placeholder = f.placeholder;
                if (f.min != null) input.min = f.min;
                if (f.max != null) input.max = f.max;
                input.className =
                    'w-full px-3 py-2 rounded-lg border border-slate-300 text-sm ' +
                    'focus:outline-none focus:ring-2 focus:ring-brand-500 focus:border-brand-500';
                if (f.readonly) {
                    input.readOnly = true;
                    input.className +=
                        ' bg-slate-100 text-slate-500 cursor-not-allowed';
                }
                if (f.type === 'tel') {
                    this._attachPhoneMask(input);
                }
                wrap.appendChild(input);
            }

            if (f.hint) {
                const hint = document.createElement('p');
                hint.className = 'text-xs text-slate-400 mt-1';
                hint.textContent = f.hint;
                wrap.appendChild(hint);
            }
            form.appendChild(wrap);
        });

        const modal = document.getElementById('modal');
        modal.classList.remove('hidden');
        modal.classList.add('flex');

        const first = form.querySelector('input');
        if (first) setTimeout(() => first.focus(), 50);

        form.onsubmit = (e) => { e.preventDefault(); this.submit(); };
        if (window.renderIcons) renderIcons();
    },

    // Professional rasm yuklash komponenti (drag&drop + preview)
    _buildUploader(f) {
        const box = document.createElement('div');

        const input = document.createElement('input');
        input.type = 'file';
        input.name = f.name;
        input.accept = f.accept || 'image/*';
        input.className = 'hidden';

        const zone = document.createElement('div');
        zone.className =
            'border-2 border-dashed border-slate-300 rounded-xl p-5 ' +
            'text-center cursor-pointer hover:border-brand-400 ' +
            'hover:bg-brand-50/40 transition';
        zone.innerHTML =
            '<div class="flex flex-col items-center gap-2 text-slate-500">' +
            '<i data-lucide="upload" class="w-8 h-8 text-brand-500"></i>' +
            '<p class="text-sm font-medium text-slate-600">Rasm tanlash</p>' +
            '<p class="text-xs text-slate-400">yoki faylni shu yerga tashlang</p>' +
            '<p class="text-xs text-slate-400">JPG, PNG, BMP · max 8MB</p>' +
            '</div>';

        const preview = document.createElement('div');
        preview.className = 'hidden items-center gap-3 p-3 rounded-xl ' +
            'border border-slate-200 bg-slate-50';

        const showPreview = (file) => {
            if (!file) return;
            const url = URL.createObjectURL(file);
            const kb = (file.size / 1024).toFixed(0);
            preview.innerHTML =
                '<img src="' + url + '" class="w-14 h-14 rounded-lg ' +
                'object-cover border border-slate-200">' +
                '<div class="min-w-0 flex-1">' +
                '<p class="text-sm font-medium text-slate-700 truncate">' +
                file.name + '</p>' +
                '<p class="text-xs text-slate-400">' + kb + ' KB</p></div>' +
                '<button type="button" class="p-2 rounded-lg ' +
                'hover:bg-red-100 text-red-500 shrink-0">' +
                '<i data-lucide="x" class="w-4 h-4"></i></button>';
            preview.querySelector('button').onclick = () => {
                input.value = '';
                preview.classList.add('hidden');
                preview.classList.remove('flex');
                zone.classList.remove('hidden');
            };
            zone.classList.add('hidden');
            preview.classList.remove('hidden');
            preview.classList.add('flex');
            if (window.renderIcons) renderIcons();
        };

        zone.onclick = () => input.click();
        input.onchange = () => showPreview(input.files[0]);

        // Drag & drop
        ['dragover', 'dragenter'].forEach(ev =>
            zone.addEventListener(ev, (e) => {
                e.preventDefault();
                zone.classList.add('border-brand-500', 'bg-brand-50');
            }));
        ['dragleave', 'drop'].forEach(ev =>
            zone.addEventListener(ev, (e) => {
                e.preventDefault();
                zone.classList.remove('border-brand-500', 'bg-brand-50');
            }));
        zone.addEventListener('drop', (e) => {
            const file = e.dataTransfer.files[0];
            if (!file) return;
            const dt = new DataTransfer();
            dt.items.add(file);
            input.files = dt.files;
            showPreview(file);
        });

        box.appendChild(input);
        box.appendChild(zone);
        box.appendChild(preview);
        return box;
    },

    // O'zbekiston telefon raqami: +998 XX XXX XX XX
    // Faqat raqam qabul qiladi, avtomatik formatlaydi.
    _phoneDigits(value) {
        // 998 prefiksidan keyingi milliy raqamlar (max 9 ta)
        let d = String(value || '').replace(/\D/g, '');
        if (d.startsWith('998')) d = d.slice(3);
        return d.slice(0, 9);
    },

    _formatPhone(value) {
        const d = this._phoneDigits(value);
        if (d.length === 0) return '';
        let out = '+998';
        if (d.length > 0) out += ' ' + d.slice(0, 2);
        if (d.length > 2) out += ' ' + d.slice(2, 5);
        if (d.length > 5) out += ' ' + d.slice(5, 7);
        if (d.length > 7) out += ' ' + d.slice(7, 9);
        return out;
    },

    _attachPhoneMask(input) {
        input.dataset.mask = 'phone';
        input.inputMode = 'numeric';
        input.maxLength = 17;  // "+998 90 123 45 67"
        if (!input.placeholder) input.placeholder = '+998 90 123 45 67';
        if (input.value) input.value = this._formatPhone(input.value);

        input.addEventListener('input', () => {
            input.value = this._formatPhone(input.value);
        });
        // Bo'sh maydonga fokus tushganda prefiks qo'yiladi
        input.addEventListener('focus', () => {
            if (!input.value) input.value = '+998 ';
        });
        // Faqat prefiks qolsa - bo'sh deb hisoblanadi (ixtiyoriy)
        input.addEventListener('blur', () => {
            if (this._phoneDigits(input.value).length === 0) input.value = '';
        });
        // Harf/belgini bloklash. Faqat bitta belgili tugmalar (a, !, ...);
        // Backspace/Delete/Arrow/Tab (key.length > 1) ta'sirlanmaydi.
        input.addEventListener('keydown', (e) => {
            if (e.ctrlKey || e.metaKey || e.altKey) return;  // nusxa/qo'yish
            if (e.key.length === 1 && !/[0-9]/.test(e.key)) {
                e.preventDefault();
            }
        });
    },

    close() {
        const modal = document.getElementById('modal');
        modal.classList.add('hidden');
        modal.classList.remove('flex');
        this._onSubmit = null;
        this._optional = [];
    },

    async submit() {
        const form = document.getElementById('modal-form');
        const data = {};
        let valid = true;
        let phoneError = false;
        const mark = (el, bad) => {
            el.classList.toggle('border-red-500', bad);
            el.classList.toggle('ring-2', bad);
            el.classList.toggle('ring-red-300', bad);
        };

        form.querySelectorAll('input').forEach(i => {
            if (i.type === 'file') {
                // Fayl maydoni - ixtiyoriy, File obyektini uzatamiz
                data[i.name] = i.files.length ? i.files[0] : null;
                return;
            }
            // Telefon mask validatsiyasi
            if (i.dataset.mask === 'phone') {
                const digits = Modal._phoneDigits(i.value);
                if (digits.length === 0) {
                    data[i.name] = '';            // bo'sh (ixtiyoriy)
                    mark(i, false);
                } else if (digits.length === 9) {
                    data[i.name] = Modal._formatPhone(i.value);
                    mark(i, false);
                } else {
                    valid = false;
                    phoneError = true;
                    mark(i, true);
                }
                return;
            }
            const v = i.value.trim();
            const isOptional = this._optional.includes(i.name);
            if (v === '' && !isOptional) {
                valid = false;
                mark(i, true);
            } else {
                mark(i, false);
            }
            data[i.name] = i.type === 'number' ? Number(v) : v;
        });
        form.querySelectorAll('select').forEach(s => {
            data[s.name] = s.value;
        });
        if (!valid) {
            Toast.err(phoneError
                ? 'Telefon raqamini to\'liq kiriting: +998 XX XXX XX XX'
                : 'Barcha maydonlarni to\'ldiring');
            return;
        }

        try {
            if (this._onSubmit) await this._onSubmit(data);
            this.close();
        } catch (e) {
            /* xato Toast'da ko'rsatilgan */
        }
    },
};

// ============ VideoModal (Live RTSP) ============
const VideoModal = {
    open(cameraId, cameraName) {
        const modal = document.getElementById('video-modal');
        const img = document.getElementById('video-stream');
        const loading = document.getElementById('video-loading');

        document.querySelector('#video-title span').textContent = cameraName || '';
        img.classList.add('hidden');
        loading.classList.remove('hidden');

        img.onload = () => {
            loading.classList.add('hidden');
            img.classList.remove('hidden');
        };
        img.onerror = () => {
            loading.innerHTML =
                '<span class="text-red-400">Kameraga ulanib bo\'lmadi</span>';
        };
        // MJPEG oqim (cache buster bilan)
        img.src = '/api/cameras/' + cameraId + '/stream?t=' + Date.now();

        modal.classList.remove('hidden');
        modal.classList.add('flex');
        if (window.renderIcons) renderIcons();
    },

    close() {
        const modal = document.getElementById('video-modal');
        const img = document.getElementById('video-stream');
        // Oqimni to'xtatish (img src tozalash)
        img.src = '';
        modal.classList.add('hidden');
        modal.classList.remove('flex');
    },
};

// ESC bilan modallarni yopish
document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') { Modal.close(); VideoModal.close(); }
});
