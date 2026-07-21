from paddleocr import PaddleOCR
e = PaddleOCR(use_angle_cls=True, lang="en", show_log=False, use_gpu=False)
print("engine ready, running OCR on POD(1)")
result = e.ocr("E:/DN Associates/Mock Run for Benchmarking/BabyDataset POD/POD (1).jpg", cls=True)
if result and result[0]:
    lines = [item[1][0] for item in result[0] if item and len(item)>=2]
    print(f"Got {len(lines)} lines")
    for line in lines:
        print(repr(line))
else:
    print("No result")
