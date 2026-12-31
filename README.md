# VN-Index Tracker

Trang theo dõi cá nhân, tự cập nhật sau mỗi phiên giao dịch:

- **Index** – VN-Index không gồm nhóm Vingroup (VIC, VHM, VRE, VPL) so với VN-Index, VN30, VN100; biểu đồ nến của VN-Index không gồm Vingroup (hoặc VN-Index) kèm SMA50/SMA200, kéo ngang để xem quá khứ.
- **Sector Rotation** – hiệu suất 18 nhóm ngành (ICB cấp 2 theo FiinPro) so với các chỉ số.
- **SMA & Độ rộng** – chỉ số và từng mã so với SMA20/50/200; hai biểu đồ "Cơ hội" và "Dòng tiền lan tỏa" 50 phiên; độ rộng thị trường nhiều tầng (kéo ngang để xem quá khứ): VN-Index và VN-Index không gồm Vingroup, % mã trên SMA5/20/50/200 (lọc mã thanh khoản ≥5 tỷ/phiên), độ rộng có xác nhận thanh khoản, đỉnh − đáy 52 tuần, bản đồ nhiệt theo ngành, tín hiệu "tăng hẹp" và "cú bật độ rộng" kèm thống kê lịch sử.
- **Money Flow** – bảng biến động giá phiên gần nhất, 5 phiên gần nhất và 22 phiên gần nhất của VN30 và từng ngành.
- **Tín hiệu** – gõ một mã thuộc rổ VN100 (hoặc bấm "Mã tiếp theo" để đi lần lượt A–Z) để xem khung X, nến kèm SMA50/SMA150/SMA200, khối lượng, RSI(14), MFI(14), độ rộng dải Bollinger; kèm bảng các mã có tín hiệu ở phiên gần nhất.

## Cách hoạt động

| Thành phần | Vai trò |
|---|---|
| `scripts/fetch.py` | Tải giá, vốn hóa, sự kiện quyền từ API công khai của VNDirect; rổ VN30/VN100 từ KBS. |
| `data/store/` | Kho dữ liệu lịch sử từ 02/01/2020, lưu ngay trong repo (mỗi tháng một file). |
| `scripts/compute.py` | Tính các chỉ số và ghi ra `site/data.json`. |
| `scripts/signals.py` | Tính chỉ báo tab Tín hiệu cho rổ VN100, ghi ra `site/signals.json` và `site/tickers/<MÃ>.json`. |
| `data/store/ohlc/` | Giá mở/cao/thấp/đóng cửa đã điều chỉnh đầy đủ (cả cổ tức tiền mặt) và khối lượng khớp lệnh của các mã VN100, mỗi mã một file. Khi nguồn điều chỉnh lại giá sau sự kiện quyền, lịch sử của mã đó được tải lại toàn bộ. |
| `site/index.html` | Trang web, đọc `data.json`. |
| `.github/workflows/update.yml` | Tự chạy lúc 16:13, 18:37, 20:23 (thứ Hai - thứ Sáu) và 05:00 sáng hôm sau (giờ Việt Nam; GitHub thường trễ 30-60 phút), rồi đăng trang lên GitHub Pages. |

## Phân ngành

- `data/sectors_fiinpro.csv`: 413 mã HOSE theo FiinPro (xuất ngày 09/11/2026).
- `data/sectors_fiinpro_hnx.csv`: 301 mã HNX theo cùng file FiinPro, dùng sẵn cho đợt chuyển toàn bộ cổ phiếu HNX sang HOSE từ 28/12/2026.

## Việc cần làm thủ công

**Khi có mã mới niêm yết trên HOSE.** Trang tự đưa mã vào tính toán và tạm xếp ngành theo ICB công khai, kèm một dòng
cảnh báo màu vàng. Để xác nhận theo FiinPro: mở `data/sectors_fiinpro.csv`, bấm biểu tượng bút chì, thêm một dòng
`MÃ,Tên công ty,Tên ngành L2` (tên ngành phải viết đúng như các dòng có sẵn), rồi bấm **Commit changes**.

**Chạy cập nhật ngay.** Vào tab **Actions** > **Cập nhật dữ liệu và đăng trang** > **Run workflow**.

**Tải lại toàn bộ lịch sử** (khi nghi dữ liệu sai): sửa bước "Tải dữ liệu mới" thành `python scripts/fetch.py --full`,
chạy một lần rồi sửa lại.

## Phương pháp

- Tỷ suất sinh lời của từng mã theo quy ước chỉ số giá, giống VN-Index: có điều chỉnh chia tách, cổ phiếu thưởng,
  cổ tức cổ phiếu; không cộng lại cổ tức tiền mặt. Vốn hóa cơ sở của phiên cũng theo quy ước này: ngày GDKHQ cổ tức tiền
  mặt dùng giá đóng cửa phiên trước, không dùng giá tham chiếu đã trừ cổ tức.
- Chỉ số ngành: bình quân gia quyền theo vốn hóa. Mã mới niêm yết hoặc chuyển sàn được tính từ phiên thứ hai trên HOSE.
  Ngoại lệ: đợt chuyển toàn bộ HNX sang HOSE ngày 28/12/2026 tính ngay từ phiên đầu, theo công bố của HOSE (`MASS_TRANSFER`).
- VN-Index không gồm Vingroup: `r_ex = (r_VNIndex − w × r_Vin) / (1 − w)`, với `r_VNIndex` là biến động của chỉ số
  chính thức và `w` là tỷ trọng vốn hóa của nhóm ở phiên trước.
- Nến VN-Index không gồm Vingroup: Đóng cửa như trên; Mở cửa dùng cùng công thức với giá mở cửa của VN-Index và 4 mã Vin.
  Cao/Thấp tính từ đường đi trong phiên theo nến 5 phút của VN-Index và 4 mã Vin (`data/store/intraday/`, tải mỗi lần chạy;
  nguồn DNSE chỉ giữ khoảng 3 tháng nên kho này có từ 18/09/2026). Các phiên trước đó là ước lượng: giả định lúc VN-Index ở
  đỉnh/đáy, nhóm Vin đi được 70% quãng từ giá đóng cửa tới đỉnh/đáy của chính nó (`EX_HL_BLEND`; kiểm định trên 63 phiên:
  sai lệch TB ~0,11% giá). Nến 14:30 của nguồn (giá dự kiến đợt ATC) bị loại. OHLC ngày của VN-Index: `data/store/index/VNINDEX_ohlc.csv`.
- Thứ tự cột ngành ở tab Money Flow được chốt theo vốn hóa ngày 13/11/2026 (`data/sector_order.json`).

## Độ rộng thị trường (tab SMA & Độ rộng)

**Cơ hội / Dòng tiền lan tỏa – 50 phiên (kiểu QMV):** trên mọi mã HOSE, "Cơ hội" chu kỳ n = % mã có giá trên SMA(n),
"Dòng tiền lan tỏa" chu kỳ n = MFI n phiên trung bình các mã (giá trị GD phiên tăng / tổng phiên tăng + giảm), n = 3, 5, 10,
20, 50, 200. Mỗi đường được co về 0–1 theo min–max trong 50 phiên đang xem nên chỉ cho biết vị trí tương đối; dùng chung
khung thời gian với biểu đồ độ rộng bên dưới. Màu SMA theo tab Tín hiệu: SMA20 xanh ngọc, SMA50 vàng, SMA200 xanh dương.

Biểu đồ nhiều tầng chung trục thời gian; kéo ngang (chuột hoặc ngón tay) hoặc bấm ◀ ▶ để xem quá khứ.

- **% mã trên SMA5/20/50/200:** tỷ lệ mã có giá đóng cửa (điều chỉnh đầy đủ) trên SMA của chính nó. Mặc định chỉ tính mã
  có giá trị giao dịch TB 20 phiên ≥ 5 tỷ đồng (`LIQ_BN` trong `scripts/compute.py`); có nút chuyển sang tất cả mã.
  Thang tuyệt đối 0–100%, không co giãn theo khung, nên quá khứ không bị vẽ lại.
- **Độ rộng có xác nhận thanh khoản:** % mã tăng có giá trị GD > TB20 trừ % mã giảm có giá trị GD > TB20; đường đen là TB 10 phiên.
- **Đỉnh − đáy 52 tuần:** (số mã lập đỉnh 250 phiên − số mã lập đáy 250 phiên) / số mã đủ 250 phiên.
- **Bản đồ nhiệt ngành:** % mã mỗi ngành trên SMA20.
- **Tăng hẹp:** chỉ số trong phạm vi 2% dưới đỉnh 50 phiên nhưng < 50% mã HOSE trên SMA50; tính riêng cho VN-Index và
  VN-Index không gồm Vingroup.
- **Cú bật độ rộng (▲):** % mã trên SMA5 từ < 25% lên > 75% trong 5 phiên.
- **Thống kê lịch sử** (từ 01/06/2020, mỗi tình huống tính một lần trong 5 phiên): % lần tăng và TB sau 20 phiên, xác suất
  chạm +3% / −3% trong 10 phiên, cho cả VN-Index và VN-Index không gồm Vingroup.

Lịch sử chỉ gồm các mã có trong kho dữ liệu, nên những năm xa thiếu các mã đã hủy niêm yết.

## Tab Tín hiệu

- **X** = DEMA(DEMA(Stochastic %K(10), α = 0,20), α = 0,13), với %K = 100 × (C − LLV(L,10)) / (HHV(H,10) − LLV(L,10)) và
  DEMA(x) = 2·EMA(x) − EMA(EMA(x)). Vẽ đối xứng ±X; hồng khi X tăng, xanh khi X giảm.
- **RSI(14)** kiểu Wilder; **MFI(14)**; **BBW** = (dải trên − dải dưới) / SMA20 × 100 của dải Bollinger(20, 2).
- Tín hiệu (có nút bật/tắt): tam giác xanh lá ở khung X khi X quay đầu tăng từ đáy ≤ 10; ở khung RSI khi RSI(14) cắt
  lên 30. Tam giác tím lớn hơn ở cả hai khung khi có combo: hai tín hiệu trên cùng xảy ra trong 10 phiên gần nhất, đúng
  lúc dưới 25% số mã HOSE đóng cửa trên SMA50 (mỗi mã nghỉ 10 phiên sau một combo). Chọn theo kiểm định các kịch bản
  A–F (12/2026); cửa sổ 10 phiên cho kết quả tốt hơn 1, 3 hay 5 phiên.
- **RS (1–99)** kiểu IBD/Minervini: điểm = 0,4·P(63) + 0,2·P(126) + 0,2·P(189) + 0,2·P(252), P(k) = hiệu suất k phiên của
  giá điều chỉnh chia cho VN-Index không gồm Vingroup; xếp hạng phần trăm trên toàn bộ cổ phiếu HOSE + MSR, tính lại mỗi
  phiên trong `compute.py` (ghi `data/cache/rs.csv.gz`, không lưu vào repo).
- **8 thẻ Trend Template** (Minervini) cạnh tên mã, theo phiên cuối khung đang xem: giá > MA150 & MA200; MA150 > MA200;
  MA200 cao hơn 22 phiên trước; MA50 > MA150 & MA200; giá > MA50; giá ≥ 1,3 × đáy 52 tuần; giá ≥ 0,75 × đỉnh 52 tuần;
  RS ≥ 70. Xanh lá là đạt, gạch ngang là chưa đạt.
- **GMMA** (ẩn, bật bằng nút "GMMA"): 12 đường EMA của giá đóng cửa điều chỉnh, ngắn hạn 3, 5, 8, 10, 12, 15 (màu vàng)
  và dài hạn 30, 35, 40, 45, 50, 60 (màu xanh), nhạt đến đậm theo chu kỳ; khi bật thì ẩn SMA50/150/200. Thẻ
  "GMMA xếp thứ tự tăng" hiện khi EMA3 > EMA5 > … > EMA60 ở phiên đang xem.
- Có thanh trượt để xem lùi về quá khứ tới 31/03/2020. Ngoài VN100 có thêm mã MSR.
- Tất cả tính trên giá điều chỉnh đầy đủ của VNDirect (`adOpen/adHigh/adLow/adClose`), khác với quy ước chỉ số giá
  dùng ở các tab còn lại.

Trang không phải khuyến nghị đầu tư.
