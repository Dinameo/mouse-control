# mouse-control

[![Windows CI](https://img.shields.io/github/actions/workflow/status/Dinameo/mouse-control/ci-windows.yml?branch=main&style=flat-square&label=windows%20ci)](https://github.com/Dinameo/mouse-control/actions/workflows/ci-windows.yml) [![License](https://img.shields.io/github/license/Dinameo/mouse-control?style=flat-square)](LICENSE) [![Rust](https://img.shields.io/badge/rust-1.89%2B%20%C2%B7%20edition%202024-DEA584?style=flat-square)](Cargo.toml) [![Platform](https://img.shields.io/badge/platform-Windows%2010%2F11%20%C2%B7%20UIA%20COM-0078D6?style=flat-square)](#cài-đặt-và-chạy-thử) [![Verification](https://img.shields.io/badge/verification-2%2C410%2B%20tests%20%C2%B7%2016%2F16%20assertions-2EA44F?style=flat-square)](#kiểm-thử-và-tái-lập)

Nền tảng điều khiển máy tính cục bộ trên Windows, độ trễ cỡ mili-giây, gồm thư viện Rust, MCP Server (`mouse-control mcp`) và CLI (`mouse-control` / lệnh tắt `mc`). Agent đọc giao diện qua cây trợ năng **UI Automation (UIA)**, thao tác trực tiếp bằng **Layer-1 Native Pattern**, và nhiều agent chạy song song trên các cửa sổ khác nhau mà không chiếm chuột vật lý.

Dự án kế thừa và mở rộng [`vercel-labs/agent-desktop`](https://github.com/vercel-labs/agent-desktop) (`v1.4.0`, commit `43d839c`, Apache-2.0); bản quyền và thông báo gốc giữ nguyên trong [`LICENSE`](LICENSE) và [`NOTICE`](NOTICE).

## Demo kiểm thử 4 agent song song

![Kiểm thử tự động 4 Agent chạy song song hoàn toàn headless qua UIA Layer-1 và PrintWindow](docs/assets/parallel-multi-agent-test-demo.gif)

Video gốc: [`docs/videos/computer-use-parallel-test.mp4`](docs/videos/computer-use-parallel-test.mp4) (`1280x720 @ 24fps`, H.264/avc1 `+faststart`, `20.0s`, `701 KB`). Telemetry của lần chạy: [`docs/videos/parallel-test-video-telemetry.json`](docs/videos/parallel-test-video-telemetry.json). Ảnh đối chứng `PrintWindow`: [`docs/assets/phase3-parallel-verification.png`](docs/assets/phase3-parallel-verification.png). Script tái tạo: [`scripts/record_parallel_test_video.py`](scripts/record_parallel_test_video.py).

Video ghi một lần chạy thật: 4 agent (`MultiCursorHub` headless) điều khiển 4 cửa sổ Win32 trên 4 luồng STA riêng (`DistinctHWNDs = 4`, `DistinctTIDs = 4`, mở bằng `SW_SHOWNOACTIVATE`, chụp bằng `PrintWindow`). Kết quả: `16/16` assertion PASS, `allow_physical_fallback = false`, `mouse_moved = false` (`0.0 px`), `focus_stolen = false`, `leaked_pids = 0`.

| Hồi | Nội dung | Số đo của lần chạy |
| :--- | :--- | :--- |
| 1. Quan sát | `cu_list_windows` và `mc windows` (`mouse-control mc windows`) tìm 4 cửa sổ; 4 lệnh `cu_structured_snapshot` song song | MCP `1.29 ms`, CLI `22.80 ms`; 4 snapshot song song wall `1,177.21 ms` |
| 2. Thao tác | `SetValue`, `Toggle`, `Invoke` song song trên 4 cửa sổ, rồi incremental diff | wall `19.24 ms` / `28.93 ms` / `53.46 ms`, `4/4 delivered_verified`; diff MCP `-94.43%`; CLI khi không đổi `203 B` (`-99.22%`) |
| 3. Cô lập lỗi | `SCALE-NO-HOL`: giữ khóa cửa sổ `W1`, gửi thao tác tới `W2..W4`; sau đó dịch `W1` để thử tham chiếu cũ | `W2 = 5.97 ms`, `W3 = 3.77 ms`, `W4 = 6.24 ms` (`< 50 ms`); `W1` trả `TIMEOUT` sau `229.55 ms` (`not_delivered/safe`); dịch `82.37 px` bị chặn bằng `STALE_REF` (`bounds_shifted`), không ghi đè dữ liệu |
| 4. Dọn dẹp | Dừng hub, đóng cửa sổ, kiểm tra con trỏ và tiến trình | hub dừng, `0` cửa sổ còn sống, `leaked_pids = 0`, `mouse_moved = false` |

## Mục lục

- [Demo kiểm thử 4 agent song song](#demo-kiểm-thử-4-agent-song-song)
- [Accessibility-first và vision-first](#accessibility-first-và-vision-first)
- [Kiến trúc hệ thống](#kiến-trúc-hệ-thống)
- [Mô hình đồng thời 2 tầng khóa](#mô-hình-đồng-thời-2-tầng-khóa)
- [Cài đặt và chạy thử](#cài-đặt-và-chạy-thử)
- [Tích hợp MCP Server](#tích-hợp-mcp-server)
- [Quy trình CLI](#quy-trình-cli)
- [Kết quả benchmark](#kết-quả-benchmark)
- [Kiểm thử và tái lập](#kiểm-thử-và-tái-lập)
- [Cấu trúc thư mục](#cấu-trúc-thư-mục)
- [Giấy phép](#giấy-phép)

## Accessibility-first và vision-first

Agent kiểu vision-first chụp màn hình, gửi ảnh cho mô hình thị giác rồi bấm theo tọa độ. `mouse-control` đọc cây UIA có cấu trúc và gọi pattern của chính control đó. Số liệu bên dưới lấy từ [`docs/phase1-benchmark-results.json`](docs/phase1-benchmark-results.json) và [`docs/phase3-parallel-benchmark-results.json`](docs/phase3-parallel-benchmark-results.json).

| Tiêu chí | Vision-first (ảnh chụp + tọa độ) | Accessibility-first (`mouse-control`) |
| :--- | :--- | :--- |
| Độ trễ quan sát | Chụp và mã hóa PNG `1920x1080` cục bộ: p50 `260.91 ms`, chưa tính suy luận mô hình | UIA `CacheRequest`: p50 `16.82 ms` (`15.51x`); `cu_list_windows` p50 `8.32 ms` |
| Payload ngữ cảnh | PNG `334,932 B`, base64 `446,576 B` | Notepad 1 tab: MCP full `23,457 B`, delta `1,703 B`; CLI `--diff` `203 B` |
| Độ chính xác và chống trôi cửa sổ | Tọa độ suy ra từ ảnh; cửa sổ dịch chuyển thì cú bấm rơi vào chỗ khác | Mỗi `ref` mang fingerprint (`hwnd`, `runtime_id`, `control_type`, `automation_id`, `name`, `bounds`); lệch quá ngưỡng thì trả `STALE_REF`, không bấm |
| Chuột và tiêu điểm của người dùng | Bấm bằng input vật lý, cần chuột và cửa sổ ở foreground | Layer-1 pattern chạy nền; Layer-2 `SendInput` chỉ chạy khi bật `allow_physical_fallback` (mặc định `false`) |
| Nhiều agent song song | Một con trỏ vật lý, các agent phải xếp hàng | Khóa theo từng `HWND`; S2 `N = 4` đạt `273.6 ops/s` (`2.34x` so với `N = 1`) |
| Mã lỗi và `disposition` | Agent phải chụp lại màn hình để đoán thao tác đã xảy ra hay chưa | Mã `SCREAMING_SNAKE_CASE` (`TIMEOUT`, `STALE_REF`, `WINDOW_NOT_FOUND`) kèm `disposition` (`delivery`, `retry`) cho biết có an toàn để thử lại |

## Kiến trúc hệ thống

![Kiến trúc hệ thống mouse-control](docs/assets/01-system-architecture.png)

Một codebase biên dịch ra binary chính `mouse-control` (cùng lệnh tắt `mc` trên terminal và binary tương thích ngược `agent-desktop`), phục vụ cả CLI (`mc ...` / `mouse-control mc ...`) và MCP Server qua stdio (`mouse-control mcp`), cùng gọi vào lõi Rust trong cùng tiến trình:

- **Quan sát.** `BulkUiaTreeSource` gom thuộc tính cây UIA qua `FindAllBuildCache`; `StructuredSnapshot` tách `regions` (vùng ngữ nghĩa, có `content_hash`) và `controls` (phần tử tương tác, có `ref_id`); `thin_tree` báo cây Chromium/Electron quá mỏng và cho phép bật CDP trên loopback.
- **Thực thi 2 lớp.** `ActionRouter` chọn Layer 1 khi control có một trong 6 pattern của `SemanticPattern`: `Invoke`, `Value`, `Toggle`, `SelectionItem`, `ExpandCollapse`, `Scroll`. Không có pattern phù hợp thì chỉ đi Layer 2 (`SendInput`, hiệu chỉnh DPI) khi lời gọi bật `allow_physical_fallback`.
- **Kiểm tra tham chiếu trước khi chạm.** `StaleRef` so fingerprint của `ref` với phần tử đang sống; `cu_hybrid_act` trả `STALE_REF` (`disposition = not_delivered/safe`) trong 3 trường hợp: `ref` không có trong phiên (tham chiếu giả), phần tử đã đóng hoặc biến mất, và phần tử dịch chuyển (`bounds_shifted`, tâm lệch hoặc kích thước đổi quá `12 px` theo `DEFAULT_MAX_CENTER_SHIFT_PX`).
- **Hậu kiểm.** Sau thao tác, `uia_verifier` đọc lại trạng thái UIA và trả `verdict`: `delivered_verified`, `delivered_unverified`, `not_delivered` hoặc `post_action_mismatch`.
- **Kết nối UIA lạnh.** Lần khởi tạo UIA đầu tiên của tiến trình (`FIRST_TOUCH`) chạy với connection/transaction timeout `80/120 ms`; `with_fast_hwnd_connection` giới hạn `ConnectionTimeout` ở `80 ms` cho cửa sổ đã xác nhận còn bơm message, nên nhiều tiến trình CLI khởi động cùng lúc không bị kẹt ở ngưỡng `2,000 ms` mặc định của UIA.
- **Đa con trỏ.** `MultiCursorHub` (Named Pipe) vẽ con trỏ màu của từng agent trên một overlay click-through. Khi không bật hub, `MultiCursorClient::try_connect_fast` trả về ngay (`< 0.2 ms`, không ngủ chờ).

Incremental diff so sánh `region_id` và `content_hash` giữa 2 snapshot liên tiếp của cùng cửa sổ. Engine trả bản full thay cho delta ở lần chụp đầu, khi đổi cửa sổ, hoặc khi tỷ lệ vùng thay đổi vượt ngưỡng `DEFAULT_FULL_FALLBACK_THRESHOLD = 0.40`:

$$
R _ {\mathrm{churn}} = \frac{N _ {\mathrm{added}} + N _ {\mathrm{removed}} + N _ {\mathrm{changed}}}{\max(N _ {\mathrm{prev}}, N _ {\mathrm{curr}})}, \qquad \mathrm{full\ fallback} \iff R _ {\mathrm{churn}} \gt 0.40
$$

## Mô hình đồng thời 2 tầng khóa

![Mô hình đồng thời 2 tầng khóa và chống nghẽn đầu hàng](docs/assets/02-concurrency-and-locking-flow.png)

| Tầng | Kiểu | Tên mutex | Phạm vi giữ khóa |
| :--- | :--- | :--- | :--- |
| 1 | `WindowActionMutex` | `Local\computer-use-hwnd-<hwnd>` | Toàn bộ thao tác trên một cửa sổ; các `HWND` khác nhau không chặn nhau, kể cả giữa tiến trình CLI và MCP |
| 2 | `PhysicalInputMutex` | `Local\computer-use-physical-input` | Chỉ quanh lời gọi `SendInput` của Layer 2, nhả trước khi hậu kiểm |

Trong một tiến trình MCP, `LockManager` cấp lease theo cửa sổ cho từng agent. Tranh chấp ở cả hai tầng đều trả `TIMEOUT` với `disposition = {"delivery": "not_delivered", "retry": "safe"}`, nên agent biết thao tác chưa xảy ra và có thể thử lại. Probe `SCALE-NO-HOL` giữ khóa `W1` rồi gửi thao tác tới `W2..W4`: cả 3 đợt MCP, CLI và hỗn hợp đều hoàn thành dưới `400 ms` (`3/3` mỗi đợt), tức một cửa sổ bận không chặn hàng đợi của các cửa sổ khác.

Hệ số tăng tốc song song trong benchmark là thông lượng với $N$ agent trên $N$ cửa sổ (mỗi cửa sổ một luồng STA) chia cho thông lượng với 1 agent:

$$
S(N) = \frac{T(N)}{T(1)}
$$

## Cài đặt và chạy thử

Yêu cầu: Windows 10/11 x64, Rust `1.89` trở lên (`x86_64-pc-windows-msvc`), Visual Studio Build Tools có MSVC C++ và Windows SDK.

```powershell
cargo build --release --bin mouse-control --bin mc
.\target\release\mouse-control.exe --version                    # kiểm tra binary chính
.\target\release\mc.exe windows --title Notepad                 # liệt kê cửa sổ qua lệnh tắt mc
.\target\release\mouse-control.exe mcp                          # chạy MCP Server qua stdio
```

### Tích hợp MCP Server

Khai báo binary trong cấu hình MCP của client (Claude Desktop, Cursor và các client tương tự):

```json
{
  "mcpServers": {
    "mouse-control": {
      "command": "<path-to-mouse-control>/target/release/mouse-control.exe",
      "args": ["mcp"]
    }
  }
}
```

Bên cạnh các lệnh `desktop_*` kế thừa, server có 4 tool đường nóng chạy trong tiến trình:

| Tool | Chức năng | Tham số chính |
| :--- | :--- | :--- |
| `cu_list_windows` | Liệt kê cửa sổ top-level (`window_id`, `hwnd`, `title`, `app`, `pid`, `bounds`) | `app`, `title_contains`, `timeout_ms` |
| `cu_structured_snapshot` | Snapshot 2 tầng `regions`/`controls`; lần đầu trả `full`, các lần sau trả `delta` theo cặp `(agent_id, window_id)` | `window`, `incremental` (mặc định `true`), `agent_id`, `max_depth`, `max_nodes`, `reset_baseline` |
| `cu_hybrid_act` | Thao tác qua `HybridExecutor`: kiểm tra `StaleRef`, Layer 1/Layer 2, hậu kiểm, cập nhật con trỏ trên hub | `window`, `action`, `ref_id` hoặc `control_name` + `role`, `value`, `allow_physical_fallback` (mặc định `false`), `agent_id` |
| `cu_multicursor_hub` | Bật, tắt, xem trạng thái hub và đăng ký agent (tên, màu con trỏ) | `action` (`start`/`stop`/`status`/`register_agent`), `enable_overlay`, `agent_id`, `agent_name`, `cursor_color` |

Tool `cu_region_ocr` (OCR một vùng màn hình) chỉ dùng khi được gọi tường minh. Cấu hình cho từng client và luồng 2 agent mẫu: [`docs/MCP_CLI_GUIDE.md`](docs/MCP_CLI_GUIDE.md). Định dạng envelope JSON: [`docs/json-output.md`](docs/json-output.md).

### Quy trình CLI

Các lệnh dưới đây giả định `mouse-control` và `mc` nằm trong `PATH` (ví dụ `~/.cargo/bin`, hoặc thay bằng `.\target\release\mc.exe` / `.\target\release\mouse-control.exe`):

```powershell
# Gọi nhanh qua lệnh tắt `mc` trên terminal:
mc windows --title Notepad                                      # tìm cửa sổ (hwnd, title, pid, bounds)
mc snapshot --window Notepad --max-depth 12                     # snapshot full, in ref dạng @<snapshot_id>:eN
mc act --window Notepad --ref '@<snapshot_id>:e3' --action set-value --value 'xin chao'
mc snapshot --window Notepad --diff                             # chỉ trả phần thay đổi so với lần trước

# Hoặc gọi tường minh qua `mouse-control mc` (tương thích ngược với `mouse-control cu`):
mouse-control mc windows --title Notepad
mouse-control mc snapshot --window Notepad --diff
mouse-control mc hub --pipe '\\.\pipe\cu-demo' --duration-ms 600000
mouse-control mc act --window Notepad --ref '@<snapshot_id>:e5' --action invoke --agent alpha --hub-pipe '\\.\pipe\cu-demo'
```

`--action` nhận `invoke`, `set-value`, `toggle`, `select`, `expand`, `collapse`, `scroll`. Phản hồi `mc act` (`mouse-control mc act`) có `validate_ms`, `act_ms`, `verify_ms`, `total_ms` và `payload_bytes`. Danh sách cờ đầy đủ: `mouse-control mc <lệnh> --help` hoặc `mc <lệnh> --help`.

## Kết quả benchmark

Đo trên Windows 11 Home (Build 26300), Intel Core i5-1240P (12C/16T), `Microsoft.WindowsNotepad 11.2609.11.0` (WinUI3), 100% headless (`SW_SHOWNOACTIVATE`, `allow_physical_fallback = false`). Trước: `117e0fb`. Sau: `655f872` (S1-S4) và `86b7ae3` (S5, Notepad); cả hai đều có trong `main` tại `ef438dd`. Phân tích đầy đủ: [`docs/PHASE3_PARALLEL_BENCHMARK_REPORT.md`](docs/PHASE3_PARALLEL_BENCHMARK_REPORT.md) và [`docs/PHASE1_REPORT.md`](docs/PHASE1_REPORT.md).

![Biểu đồ độ trễ p50 và dung lượng payload Before vs After Phase 3](docs/assets/03-latency-and-payload-benchmark.png)

**Độ trễ đơn luồng, p50, trước và sau tối ưu Phase 3** (Notepad 1 tab: `68` nút / `26` control; Notepad 13 tab + Settings: `101` nút / `23` control):

| Phép đo | Trước (ms) | Sau (ms) | Tăng tốc |
| :--- | ---: | ---: | ---: |
| MCP `cu_hybrid_act` (`set_value`), `N = 1` | 492.25 | 5.52 | **89.21x** |
| MCP `cu_hybrid_act` (`set_value`), `N = 4` | 914.22 | 16.46 | **55.53x** |
| MCP `cu_list_windows`, `N = 1` | 148.24 | 8.32 | **17.82x** |
| MCP snapshot full, Notepad 13 tab + Settings | 873.83 | 51.07 | **17.11x** |
| MCP snapshot full, Notepad 1 tab | 401.15 | 59.42 | **6.75x** |
| MCP snapshot delta, Notepad 1 tab | 426.19 | 56.45 | **7.55x** |
| CLI `cu act` (`set-value`, tiến trình lạnh), `N = 1` | 716.86 | 85.26 | **8.41x** |
| CLI `cu act` (`set-value`, tiến trình lạnh), `N = 4` | 1,224.07 | 115.69 | **10.58x** |

**Dung lượng payload.** Ảnh chụp tham chiếu lấy từ benchmark Phase 1 (toàn màn hình `1920x1080`: PNG `334,932 B`, base64 `446,576 B`), không phải ảnh của cùng cửa sổ Notepad. Trên Notepad 1 tab, MCP `cu_structured_snapshot` giảm từ `23,457 B` (full) xuống `1,703 B` (delta, `-92.74%`); CLI `cu snapshot --diff` giảm từ `11,102 B` xuống `203 B` (`-98.17%`).

![Biểu đồ mở rộng đa luồng N=1..8 và chống nghẽn đầu hàng SCALE-NO-HOL](docs/assets/04-parallel-scaling-and-no-hol.png)

**Mở rộng đa luồng S1-S5** (fixture STA, mỗi cửa sổ một luồng, `DistinctTIDs = N`, `20` vòng đo + `3` warmup):

| Kịch bản | Kết quả sau tối ưu | Ghi chú |
| :--- | :--- | :--- |
| S1 quan sát song song | Light delta (~24 control), `N = 4`: p50 `187.89 -> 137.56 ms` (`1.37x`) | Heavy Win32 (~304 control) chậm hơn ở `N = 2/4` (`0.42x` đến `0.64x`), xem báo cáo mục 4.1 |
| S2 Layer-1 act song song | `N = 2`: `242.4 ops/s` (`2.07x`); `N = 4`: `273.6 ops/s` (`2.34x`) | `N = 8` giảm còn `160.3 ops/s` (`1.37x`); verified `100%` |
| S3 tranh chấp cùng cửa sổ | `N = 2/4/8`: chặn đúng `1/1`, `3/3`, `7/7` lần tranh chấp; `STALE_REF` bắt `6/6`, `12/12`, `24/24` | `0` panic, `0` hỏng dữ liệu, `0` bấm nhầm |
| S4 tải hỗn hợp + hub IPC | RTT p50 `34.1 us` (`N = 4`) và `40.9 us` (`N = 8`); `177` và `151 msg/s` | `0` lỗi IPC, hồ sơ con trỏ còn nguyên |
| S5 chu kỳ 5 thao tác | Warm MCP `N = 1`: `0.64 -> 5.83 cyc/s` (`10.83x` p50 chu kỳ); `N = 4`: `1.49 -> 10.65 cyc/s` (`7.25x`); Cold CLI `N = 4`: `1.00 -> 3.12 cyc/s` (`3.45x`) | Mỗi chu kỳ: snapshot full, `SetValue`, `Invoke`, `Toggle`, delta |
| Notepad thật, `cu_hybrid_act` | `N = 4`: `4.31 -> 222.35 ops/s` | `DistinctTIDs = 4`, `0` lỗi |
| `SCALE-NO-HOL` | Khi `W1` bị giữ khóa: MCP `3/3` (max `45.30 ms`), CLI `3/3` (max `183.24 ms`), hỗn hợp `3/3` (max `216.56 ms`) | Ngưỡng `400 ms`; `W1` trả `TIMEOUT` đúng hợp đồng |

Trên fixture Win32 nhỏ (Tier 1, `11` nút / `8` control), MCP snapshot full giảm từ `71.21 ms` xuống `16.03 ms` (`4.44x`).

## Kiểm thử và tái lập

| Phạm vi | Lệnh | Kết quả tại commit này |
| :--- | :--- | :--- |
| `agent-desktop-core` | `cargo test -p agent-desktop-core` | `2,107` unit test + `2` doc-test PASS |
| `agent-desktop` (bin) | `cargo test -p agent-desktop --bins` | `253` PASS, gồm `doc_literal_drift` (lệnh `mc`/`cu` và tool `cu_*` trong README phải khớp CLI) |
| `agent-desktop` (tích hợp) | `cargo test -p agent-desktop --test '*'` | `53` test trong `10` suite PASS (`cli_process`, `phase2_cli_wiring`, `phase2_mcp_wiring`, `mcp_process`, ...) |
| Kịch bản video 4 agent | `python scripts/record_parallel_test_video.py` | `16/16` assertion PASS |

Tổng `2,410+` test gồm `2,107` unit test của core (+ `2` doc-test), `253` unit test của bin và `53` test tích hợp. Lệnh `cargo test -p agent-desktop --tests` chạy cả unit test của bin lẫn `53` test tích hợp; `--test '*'` chỉ chạy `53` test tích hợp.

CI ([`ci-windows.yml`](.github/workflows/ci-windows.yml)) chạy `cargo check` và `cargo test` cho `agent-desktop-core` và `agent-desktop-windows` trên `windows-latest` mỗi lần push hoặc mở pull request vào `main`.

```powershell
$env:CARGO_BUILD_JOBS = '4'
cargo test -p agent-desktop-core
cargo test -p agent-desktop --tests      # 253 unit test của bin + 53 test tích hợp

python scripts/record_parallel_test_video.py     # chạy lại kịch bản 4 agent, ghi MP4 và GIF
python scripts/readme_figures/make_all.py        # dựng lại 4 biểu đồ từ dữ liệu JSON trong docs/
```

Script quay video cần bản build `--release`, Python 3 với Pillow và `ffmpeg`; thêm `--json-out <file>` để ghi telemetry của lần chạy. Script biểu đồ cần Pillow, Chrome hoặc Edge, font Segoe UI và Cascadia Mono (chi tiết trong [`scripts/readme_figures/README.md`](scripts/readme_figures/README.md)). Lệnh chạy lại benchmark S1-S5 nằm ở mục 7 của [`docs/PHASE3_PARALLEL_BENCHMARK_REPORT.md`](docs/PHASE3_PARALLEL_BENCHMARK_REPORT.md).

## Cấu trúc thư mục

```text
mouse-control/
├── .github/workflows/ci-windows.yml       # CI: cargo check + cargo test (core, windows)
├── crates/
│   ├── core/src/
│   │   ├── snapshot/                      # StructuredSnapshot, IncrementalDiffEngine, thin_tree
│   │   ├── control/                       # ActionRouter, StaleRef, hậu kiểm
│   │   └── multi_agent/                   # AgentRegistry, LockManager, giao thức hub
│   ├── windows/
│   │   ├── src/tree/                      # UIA walker, BulkUiaTreeSource, FIRST_TOUCH
│   │   ├── src/control/                   # HybridExecutor, WindowActionMutex, PhysicalInputMutex
│   │   ├── src/multi_cursor/              # MultiCursorHub (Named Pipe), overlay click-through
│   │   ├── examples/                      # phase3_parallel_benchmark (S1-S4), demo đa con trỏ
│   │   └── tests/                         # test UIA trực tiếp trên cửa sổ Win32 thật
│   └── linux/, macos/, ffi/               # adapter và C ABI kế thừa từ upstream
├── src/                                   # binary mouse-control / mc (và agent-desktop): CLI (cli_args/, dispatch/) và MCP (mcp/)
├── docs/
│   ├── assets/                            # biểu đồ README, GIF demo, ảnh kiểm chứng
│   ├── videos/                            # video kiểm thử 4 agent, parallel-test-video-telemetry.json
│   ├── MCP_CLI_GUIDE.md, json-output.md   # hướng dẫn MCP/CLI, định dạng JSON
│   └── PHASE1_REPORT.md, PHASE3_PARALLEL_BENCHMARK_REPORT.md, *-results.json
├── scripts/
│   ├── readme_figures/                    # mã nguồn 4 biểu đồ README
│   ├── record_parallel_test_video.py      # kịch bản quay video 4 agent
│   └── phase3_mcp_cli_parallel_bench.py, generate_phase3_visuals.py
├── skills/, tests/, probes/, providers/   # skill cho agent, fixture và test kế thừa từ upstream
├── LICENSE, NOTICE                        # Apache-2.0, ghi nhận upstream
└── Cargo.toml                             # Rust workspace (edition 2024, rust-version 1.89)
```

<details>
<summary>Nhánh tính năng và tag checkpoint</summary>

| Nhánh | Nội dung |
| :--- | :--- |
| `feat/vendor-agent-desktop` | Kế thừa `vercel-labs/agent-desktop v1.4.0` cùng `LICENSE`, `NOTICE` |
| `feat/step1-ui-regions-diff` | `regions`/`controls`, `IncrementalDiffEngine`, `thin_tree` |
| `feat/step2-hybrid-control` | Router 2 lớp, `StaleRef`, hậu kiểm UIA, `HybridExecutor` |
| `feat/step2-multicursor-overlay` | `AgentRegistry`, `LockManager`, Named Pipe hub, overlay đa con trỏ |
| `feat/step5-demo-benchmark` | Demo 3 agent, benchmark 6 nhóm chỉ số |
| `feat/phase2-mcp-cli-integration` | 4 tool MCP `cu_*` và 4 lệnh `agent-desktop cu` |
| `feat/phase2b-cdp-optin` | CDP opt-in cho cây Chromium/Electron mỏng |
| `feat/phase2c-targeted-fallback-verify` | OCR vùng, khóa thao tác dùng chung giữa CLI và MCP |
| `feat/phase3-perf-and-parallel-benchmark` | Tối ưu UIA/MCP/CLI, khóa theo `HWND`, benchmark S1-S5 |
| `docs/readme-charts-video-demo` | README này, 4 biểu đồ, video kiểm thử |

| Tag | Commit |
| :--- | :--- |
| `checkpoint/phase1/complete-20261202` | `b28e97d` |
| `checkpoint/phase2a/complete-20261202` | `0af33bd` |
| `checkpoint/phase3/complete-20261204` | `ef438dd` |
| `checkpoint/readme-video/media-ready-20261206` | `66ac836` |

Danh sách đầy đủ: `git tag -l 'checkpoint/*'`.

</details>

## Giấy phép

Apache-2.0, xem [`LICENSE`](LICENSE). Mã kế thừa từ `vercel-labs/agent-desktop` giữ nguyên ghi nhận trong [`NOTICE`](NOTICE).
