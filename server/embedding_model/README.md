# 임베딩 모델

- 원본: [jhgan/ko-sroberta-multitask](https://huggingface.co/jhgan/ko-sroberta-multitask) (바탕 모델 KLUE-RoBERTa base)
- 라이선스: CC BY-SA 4.0. 원본 모델 카드에는 라이선스 표기가 없고, 바탕 모델과 파생 모델 카드가 CC BY-SA 4.0이다. 이 폴더의 파일도 같은 조건을 따른다.
- 변경: ONNX로 내보낸 뒤 가중치를 per-channel int8로 동적 양자화했다. 텐서마다 파일 하나로 나눠 저장했다(저장소 파일 크기 제한).
- 다시 만들기: `python scripts/export_embedding_model.py server/embedding_model` (torch, transformers, onnx, onnxruntime이 있는 노트북 가상환경)
- 문서 벡터(`data/reviewed/chunks/`)는 이 파일로 만들었다. 모델을 바꾸면 `manage.py embed_sources`로 문서 벡터를 다시 만든다.
