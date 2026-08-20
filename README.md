<!--
  Cypher_Mediafire — Raven Hub / Cypher Office
  Coded by: Cypher
-->

<div align="center">

```
╔═╗╦ ╦╔═╗╦ ╦╔═╗╦═╗   ╔╦╗╔═╗╔╦╗╦╔═╗╔═╗╦╦═╗╔═╗
║  ╚╦╝╠═╝╠═╣║╣ ╠╦╝   ║║║║╣  ║║║╠═╣╠╣ ║╠╦╝║╣ 
╚═╝ ╩ ╩  ╩ ╩╚═╝╩╚═   ╩ ╩╚═╝═╩╝╩╩ ╩╚  ╩╩╚═╚═╝
        ▚ R A V E N   S I G N A L ▞         
```

**Cypher_Mediafire v1.0.0** · official MediaFire Core API v1.5 client
**Raven Hub — Cypher Office** ◆ coded by **Cypher**

</div>

---

## 🇬🇧 English

### What it is

A terminal client for **your own** MediaFire account. It talks only to the
**official MediaFire Core API v1.5** — no scraping, no unofficial endpoints, no
anti-bot evasion. Browse, search, upload, and download from the command line
with resumable transfers and hash verification.

### Highlights

| Feature | Detail |
| --- | --- |
| Official API only | Session token v2 + the documented MD5 call-signature chain |
| Smart uploads | `upload/instant` → `upload/simple` → `upload/resumable`, chosen automatically |
| Resumable both ways | Multi-chunk uploads skip units already in the cloud; downloads resume by byte range |
| Integrity | SHA-256 on every upload unit; downloads verified against the reported digest |
| Safe by default | TLS enforced, secrets never logged, config stored `0600`, path-traversal guards |
| Scriptable | `--json` on every read command, deterministic exit codes |

### Install

```bash
git clone https://github.com/NggKhaiz/MEDIAFILE_TOOL.git
cd MEDIAFILE_TOOL
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python run.py --help
```

Requires **Python 3.11+**.

### Credentials

Register an application at <https://www.mediafire.com/developers/> to obtain an
**Application ID** and **API key**. Then either run the guided setup:

```bash
python run.py login          # prompts, verifies, saves to config.json (mode 0600)
```

…or export environment variables (they always win over the config file):

```bash
export CYPHER_MF_EMAIL="you@example.com"
export CYPHER_MF_PASSWORD="…"
export CYPHER_MF_APPLICATION_ID="…"
export CYPHER_MF_API_KEY="…"
```

Config file location: `${XDG_CONFIG_HOME:-~/.config}/cypher_mediafire/config.json`
(override with `--config` or `CYPHER_MF_CONFIG`). It is git-ignored and written
owner-only; the tool warns if the permissions are ever widened.

### Usage

```bash
python run.py whoami                             # account + storage
python run.py ls                                 # root folder
python run.py ls <folderkey>                     # any folder
python run.py tree --depth 3                     # recursive listing
python run.py search "invoice"                   # search the account
python run.py mkdir "Backups" --parent myfiles   # create a folder
python run.py links <quickkey>                   # view / normal / direct links
python run.py upload report.pdf archive.zip      # upload (auto strategy)
python run.py upload big.iso --folder-key <fk>   # into a specific folder
python run.py download <quickkey> --dest ./out   # download, resumable
python run.py download "https://www.mediafire.com/file/<key>/name/file"
python run.py rm <key> --yes                     # move to trash
python run.py config                             # effective config, redacted
```

Global flags: `--json`, `--quiet`, `--no-color`, `--no-banner`, `--config`,
`--log-level`, `--timeout`, `--retries`.

### Exit codes

| Code | Meaning | Code | Meaning |
| --- | --- | --- | --- |
| `0` | success | `5` | MediaFire API error |
| `2` | usage error | `6` | network failure |
| `3` | config / missing credentials | `7` | not found |
| `4` | authentication failed | `8` | local I/O error |
| | | `130` | interrupted (Ctrl+C) |

### Resuming transfers

- **Downloads** write to `<name>.part` and continue with an HTTP `Range`
  request. If the server ignores the range, the transfer restarts cleanly.
  The file is renamed into place only after size **and** hash checks pass.
- **Uploads** over 4 MiB use `upload/resumable`. On a re-run, the bitmap
  returned by `upload/check` is decoded and already-stored units are skipped.
- Ctrl+C exits `130` and always leaves a resumable, non-corrupt state.

### Development

```bash
pip install -r requirements-dev.txt
ruff check .          # lint
pytest -q             # tests
pytest --cov          # coverage (core/ + adapters/)
bandit -r . -c pyproject.toml
pip-audit -r requirements.txt
```

### Scope and ethics

This tool acts **only** on accounts you own or are authorised to use, through
published API endpoints, honouring MediaFire's Terms of Service and rate
limits. It deliberately does **not** implement bulk account creation, referral
or bonus farming, credential stuffing, or CAPTCHA/anti-bot evasion.

---

## 🇻🇳 Tiếng Việt

### Giới thiệu

Công cụ dòng lệnh dành cho **tài khoản MediaFire của chính bạn**. Công cụ chỉ
giao tiếp qua **API chính thức MediaFire Core API v1.5** — không cào dữ liệu,
không dùng endpoint không chính thức, không vượt qua hệ thống chống bot. Bạn có
thể duyệt, tìm kiếm, tải lên và tải xuống ngay trong terminal, hỗ trợ tiếp tục
truyền dở và kiểm tra toàn vẹn dữ liệu.

### Điểm nổi bật

| Tính năng | Chi tiết |
| --- | --- |
| Chỉ dùng API chính thức | Session token v2 + chuỗi chữ ký MD5 theo tài liệu |
| Tải lên thông minh | Tự chọn `upload/instant` → `upload/simple` → `upload/resumable` |
| Tiếp tục hai chiều | Tải lên bỏ qua phần đã có trên cloud; tải xuống tiếp tục theo byte |
| Toàn vẹn dữ liệu | SHA-256 cho từng phần tải lên; đối chiếu digest khi tải xuống |
| An toàn mặc định | Bắt buộc TLS, không ghi log bí mật, cấu hình `0600`, chặn path traversal |
| Dễ tự động hoá | `--json` cho mọi lệnh đọc, mã thoát rõ ràng |

### Cài đặt

```bash
git clone https://github.com/NggKhaiz/MEDIAFILE_TOOL.git
cd MEDIAFILE_TOOL
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python run.py --help
```

Yêu cầu **Python 3.11 trở lên**.

### Thông tin đăng nhập

Đăng ký ứng dụng tại <https://www.mediafire.com/developers/> để lấy
**Application ID** và **API key**. Sau đó chạy thiết lập có hướng dẫn:

```bash
python run.py login          # nhập thông tin, xác thực, lưu file config (quyền 0600)
```

…hoặc dùng biến môi trường (luôn được ưu tiên hơn file cấu hình):

```bash
export CYPHER_MF_EMAIL="ban@example.com"
export CYPHER_MF_PASSWORD="…"
export CYPHER_MF_APPLICATION_ID="…"
export CYPHER_MF_API_KEY="…"
```

File cấu hình nằm tại `${XDG_CONFIG_HOME:-~/.config}/cypher_mediafire/config.json`,
đã được loại khỏi Git và chỉ chủ sở hữu đọc được. Công cụ sẽ cảnh báo nếu quyền
truy cập bị nới lỏng.

### Cách dùng

```bash
python run.py whoami                             # thông tin tài khoản + dung lượng
python run.py ls                                 # thư mục gốc
python run.py tree --depth 3                     # liệt kê đệ quy
python run.py search "hoa-don"                   # tìm kiếm
python run.py mkdir "Sao luu"                    # tạo thư mục
python run.py links <quickkey>                   # lấy các liên kết
python run.py upload tailieu.pdf                 # tải lên
python run.py download <quickkey> --dest ./out   # tải xuống, có thể tiếp tục
python run.py rm <key> --yes                     # chuyển vào thùng rác
```

### Mã thoát

| Mã | Ý nghĩa | Mã | Ý nghĩa |
| --- | --- | --- | --- |
| `0` | thành công | `5` | lỗi từ API MediaFire |
| `2` | sai cú pháp | `6` | lỗi mạng |
| `3` | thiếu cấu hình / thông tin đăng nhập | `7` | không tìm thấy |
| `4` | xác thực thất bại | `8` | lỗi đọc/ghi tệp |
| | | `130` | người dùng dừng (Ctrl+C) |

### Tiếp tục khi bị gián đoạn

- **Tải xuống** ghi vào `<tên>.part` rồi tiếp tục bằng HTTP `Range`. Tệp chỉ
  được đổi tên chính thức sau khi kiểm tra đúng kích thước **và** mã băm.
- **Tải lên** tệp lớn hơn 4 MiB dùng `upload/resumable`; lần chạy sau sẽ bỏ qua
  các phần đã nằm trên cloud nhờ giải mã bitmap từ `upload/check`.
- Nhấn Ctrl+C luôn thoát với mã `130` và không để lại tệp hỏng.

### Phạm vi và nguyên tắc

Công cụ chỉ thao tác trên tài khoản bạn sở hữu hoặc được uỷ quyền, thông qua
các endpoint công khai, tuân thủ Điều khoản dịch vụ và giới hạn tần suất của
MediaFire. Công cụ **không** hỗ trợ tạo tài khoản hàng loạt, cày referral/bonus,
dò mật khẩu hay vượt CAPTCHA.

---

## Documents

| File | Purpose |
| --- | --- |
| [`docs/SPEC.md`](docs/SPEC.md) | Frozen v1.0.0 specification |
| [`docs/SECURITY.md`](docs/SECURITY.md) | STRIDE threat model, findings, residual risk |
| [`docs/LOG.md`](docs/LOG.md) | Forge memory — cycle log |
| [`CHANGELOG.md`](CHANGELOG.md) | Version history |

## License

MIT © 2026 Ngg.Khaiz (Raven Hub — Cypher Office). See [`LICENSE`](LICENSE).
All code in this repository is original Cypher Office work, written from the
specification in `docs/SPEC.md` against MediaFire's public API documentation.
No third-party source is vendored, so no `third_party/` notice file is required.
