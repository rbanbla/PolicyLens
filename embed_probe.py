# Throwaway spike: does Qwen3-Embedding-0.6B fit in this VibeHub container? Logs the cgroup limits first, so a later OOM still tells us the answer.
import pathlib, resource, time

def read(path):
    try:
        return pathlib.Path(path).read_text().strip()
    except OSError:
        return 'n/a'

def rss_mb():
    return int(next(line for line in open('/proc/self/status') if line.startswith('VmRSS')).split()[1]) // 1024

print('[embed-probe] memory.max', read('/sys/fs/cgroup/memory.max'), 'memory.current', read('/sys/fs/cgroup/memory.current'),
      'cpu.max', read('/sys/fs/cgroup/cpu.max'), 'v1 limit', read('/sys/fs/cgroup/memory/memory.limit_in_bytes'), flush=True)
import llama_cpp
started = time.perf_counter()
llm = llama_cpp.Llama('/models/Qwen3-Embedding-0.6B-Q8_0.gguf', embedding=True, pooling_type=llama_cpp.LLAMA_POOLING_TYPE_LAST,
                      n_ctx=1024, n_batch=1024, n_ubatch=1024, verbose=False)
print('[embed-probe] loaded in', round(time.perf_counter() - started, 1), 's, rss', rss_mb(), 'MB', flush=True)
query = 'Instruct: Given a web search query, retrieve relevant passages that answer the query\nQuery:청년 월세 지원 대상의 소득 기준<|endoftext|>'
llm.embed(query)
times = []
for _ in range(5):
    started = time.perf_counter(); llm.embed(query); times.append(time.perf_counter() - started)
chunk = '청년월세지원은 부모와 별도로 거주하는 무주택 청년에게 월 최대 20만원을 12개월간 지원한다. ' * 8 + '<|endoftext|>'
started = time.perf_counter(); llm.embed(chunk); chunk_s = time.perf_counter() - started
print('[embed-probe] query ms', [round(t * 1000) for t in times], 'chunk ms', round(chunk_s * 1000), 'rss', rss_mb(), 'MB',
      'peak', resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024, 'MB', 'memory.current', read('/sys/fs/cgroup/memory.current'), flush=True)
