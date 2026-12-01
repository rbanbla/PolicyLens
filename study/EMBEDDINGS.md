# 인구(페르소나) 임베딩 기록

Study 2~5에서 만든 인구 임베딩은 임베딩 모델을 바꾸기로 해서 2026-12-01에 지웠다. 같은 벡터를 다시 만들 수 없으므로 무엇을 어떻게 만들었고 어디에 썼는지를 여기에 남긴다. 결과 표는 [README.md](README.md)에 있다.

## 지운 파일

| 파일 | 모양, 자료형 | 대상 | 임베딩한 글 | 만든 코드 |
|---|---|---|---|---|
| `data/study2/persona_vectors.npy` | (3000, 1536), float64 | USA 표본 3,000명(아동 포함, 쓸 때 18세 이상만) | `persona + ' ' + professional_persona + ' ' + cultural_background` (Study 2의 `NARRATIVE`) | `study2.py prepare` |
| `data/study5/background_vectors.npy` | (3000, 1536), float64 | 같은 3,000명 | `persona + ' ' + cultural_background` (Study 5의 `BACKGROUND`, 직업 글 제외) | `study5.py prepare`의 `background_vectors()` |
| `data/personas_full/narrative/0000~0078.npy` | 10,000행씩 79개, 합계 (783005, 1536), float16, 약 2.3GB | 전체 USA 100만 명 중 18세 이상 783,005명 | Study 2의 `NARRATIVE`와 같다 | `full_pool.py embed` |
| `data/personas_full/background/0000~0078.npy` | 같다, 약 2.3GB | 같다 | Study 5의 `BACKGROUND`와 같다 | `full_pool.py embed` |

남긴 것:
- `data/personas_full/raw/train-0000{0..10}-of-00011.parquet` (약 2.6GB, 100만 행). 출처는 Hugging Face `nvidia/Nemotron-Personas-USA`, CC BY 4.0이다. 다시 임베딩할 때 이 파일을 쓴다.
- `data/personas_full/*.log`: 임베딩, 선정, 쓰기 로그
- 모든 `setup.json`: 뽑힌 사람의 `uuid`, `similarity`, 카드 전체가 들어 있다. 그래서 벡터 없이도 이미 쓴 카드로 논거 쓰기와 판정은 다시 할 수 있다. 다시 할 수 없는 것은 사람을 새로 뽑는 일과, 같은 모델 기준의 유사도 값이다.

## 만든 방법

- 모델: OpenAI `text-embedding-3-small`(1536차원). `study/study1/common.py`의 `embed()`가 `POST /v1/embeddings`를 부르고, 응답을 `index` 순서로 정렬한다. 키는 로컬 `.env`의 `OPENAI_API_KEY`이고 VibeHub 키는 쓰지 않았다.
- 한 요청에 200개씩 보냈다.
- 정규화: `study2.unit()`으로 행마다 L2 정규화를 해서 저장했다. 그래서 내적이 곧 코사인이다.
- 질의 벡터도 같은 모델로 만들고 같은 방식으로 정규화한다. 질의 글은 단계마다 다르다.
  - Study 2: 주장 문장
  - Study 4와 Study 5의 real: 힌트의 `situation`
  - Study 5의 hybrid와 hybrid_v1: `claim + ' ' + situation`
- 전체 풀(`full_pool.py embed`):
  - parquet 11개를 이름순으로 읽고, `age >= 18`인 행만 원래 순서대로 남긴다(783,005명). 벡터 파일 순서와 이 행 순서가 같아야 한다. `prepare`는 길이가 같은지만 확인한다.
  - 10,000행마다 파일 하나로 저장했다. 이미 있는 파일은 건너뛰어 이어서 돌릴 수 있다.
  - 스레드 4개를 썼다. 1분에 1M 토큰 한도에 맞추려고 글자 수/4를 토큰으로 보고 초당 20,000 단위로 속도를 맞췄다. 429 오류는 30초 기다린 뒤 다시 보냈다.
  - 행렬곱에는 BLAS가 필요해서 불러올 때 float32로 올렸다.
  - 실행 시간: narrative는 2026-11-29 19:07부터 23:28까지, background는 23:35부터 11-30 02:34까지였다. 합쳐 약 7시간 반이다.
- 이름 지우기는 임베딩한 뒤 카드를 만들 때만 한다(`study3.profile`). 그래서 임베딩한 글에는 사람 이름이 그대로 있었다.

## 벡터를 쓴 곳

| 단계 | 쓴 벡터 | 방법 |
|---|---|---|
| Study 2 rag, rag_value | `persona_vectors` | 주장과의 코사인 상위 50명, MMR(0.7)로 6명 |
| Study 3 v1, v2 persona_value | `persona_vectors` | v1은 주장 기준, v2는 역할 설명 기준. 상위 50명, MMR |
| Study 4 real, Study 5 real | `persona_vectors` / 전체 풀은 `narrative` | 나이와 직업 코드로 거른다. 5명 미만이면 직업 조건을 푼다. `situation`과의 코사인 상위 50명, MMR(0.7)로 5명 |
| Study 5 hybrid (v2) | `background_vectors` / 전체 풀은 `background` | invented 슬롯마다 성별과 나이대로 거르고 상위 50명, MMR로 1명. 앞 슬롯에서 뽑힌 사람과의 유사도를 뺀다 |
| Study 5 hybrid_v1 | 같다 | 힌트의 나이 범위로 한 번 거르고 상위 50명, MMR로 5명을 뽑아 슬롯 순서대로 짝짓는다 |
| Study 5 의미 다양성 | 저장하지 않음 | 분석할 때 논거 글을 같은 모델로 바로 임베딩한다. 역할별 5개 논거의 평균 쌍별 코사인 거리 |

MMR 점수는 `0.7 x 질의 유사도 − 0.3 x 이미 뽑힌 사람과의 최대 유사도`다. 첫 사람은 유사도 1위다.

## 모델을 바꿀 때 주의할 점

- 유사도 값(`similarity`)과 의미 다양성(`semantic_spread`)은 모델에 따라 척도가 다르다. 예전 값과 새 값을 수치로 바로 비교하지 않는다.
- 다시 임베딩하면 같은 힌트여도 다른 사람이 뽑힐 수 있다. 그러면 real, hybrid, hybrid_v1의 논거를 새로 쓰고 다시 판정해야 한다. role_only와 invented는 벡터를 쓰지 않으므로 그대로 둘 수 있다.
- 같은 논거를 다시 판정하는 것만으로도 수치가 움직인다(README의 "Study 5 전체 풀" 참고). 모델을 바꾼 효과를 보려면 바꾸지 않은 조건도 같은 패킷에 넣어 함께 다시 판정한다.
- 전체 풀에서는 직업이 좁은 역할에 같은 직업 5명이 뽑혔다. narrative 벡터의 MMR만으로는 직업 다양성이 생기지 않았다. 새 모델로 다시 할 때 직업 중복 제한을 넣을지 따로 정한다.
- 서비스의 한국어 페르소나 선정(`server/agents/tools/personas.py`)은 임베딩을 쓰지 않는다. 목록 조건으로 거르고 글자 두 개 단위 BM25로 순위를 매긴다. 여기서 지운 벡터는 오프라인 연구에서만 썼다.
