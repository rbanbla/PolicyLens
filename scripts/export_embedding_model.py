"""Export jhgan/ko-sroberta-multitask to the int8 ONNX model the server loads.

Laptop only: needs torch, transformers, onnx and onnxruntime, which the server image does not have.
Usage: python scripts/export_embedding_model.py server/embedding_model
"""
import pathlib
import sys
import onnx
import torch
from onnxruntime.quantization import QuantType, quantize_dynamic
from transformers import AutoModel, AutoTokenizer

NAME = 'jhgan/ko-sroberta-multitask'


class Encoder(torch.nn.Module):
    # transformers 5 no longer maps positional inputs, so the export names them.
    def __init__(self, model):
        super().__init__()
        self.model = model

    def forward(self, input_ids, attention_mask):
        return self.model(input_ids=input_ids, attention_mask=attention_mask).last_hidden_state


def main(out):
    out.mkdir(parents=True, exist_ok=True)
    tokenizer, model = AutoTokenizer.from_pretrained(NAME), AutoModel.from_pretrained(NAME).eval()
    tokenizer.backend_tokenizer.save(str(out / 'tokenizer.json'))
    sample = tokenizer(['예시 문장입니다'], return_tensors='pt')
    full, quantized = out / 'fp32.onnx', out / 'int8.onnx'
    axes = {'input_ids': {0: 'batch', 1: 'tokens'}, 'attention_mask': {0: 'batch', 1: 'tokens'}, 'last_hidden_state': {0: 'batch', 1: 'tokens'}}
    with torch.no_grad():
        torch.onnx.export(Encoder(model), (sample['input_ids'], sample['attention_mask']), str(full), input_names=['input_ids', 'attention_mask'],
                          output_names=['last_hidden_state'], dynamic_axes=axes, opset_version=17, dynamo=False)
    # Per-channel keeps cosine 0.994 to fp32; the default per-tensor scheme drops it to 0.96 at the same size.
    quantize_dynamic(str(full), str(quantized), weight_type=QuantType.QInt8, per_channel=True)
    # One file per tensor, so no file passes GitHub's 100MB limit.
    onnx.save_model(onnx.load(str(quantized)), str(out / 'model.onnx'), save_as_external_data=True, all_tensors_to_one_file=False, size_threshold=1024)
    full.unlink()
    quantized.unlink()


if __name__ == '__main__':
    main(pathlib.Path(sys.argv[1]))
