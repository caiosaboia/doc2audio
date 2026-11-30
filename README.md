# doc2audio

Aplicacao local (100% offline em CPU) para converter documentos (**PDF**, **EPUB**, **TXT**, **Markdown**) em audio natural ou audiobooks (`.mp3`, `.m4b` com capitulos, `.wav`) usando modelos TTS open-source do Hugging Face (**Kokoro-82M ONNX** por padrao, com arquitetura plugavel de motores).

## Recursos Principais

- **Multiplos formatos de entrada:** PDF (PyMuPDF com remocao heuristica de cabecalhos/rodapes repetidos e numeros de pagina), EPUB (EbookLib com sumario e capitulos), TXT e Markdown.
- **Normalizacao deterministica para fala:** Deshifenizacao de quebras de linha, expansao de numeros/moedas/datas (`num2words`), remocao de ruido visual e chunking semantico hierarquico.
- **Motor plugavel (`TTSEngine`):** Kokoro-82M v1.0 via ONNX Runtime (ultra rapido em CPU, suporte nativo a PT-BR, EN, ES, FR, IT) com download automatico dos pesos do Hugging Face.
- **Cache e retomada:** Cada chunk e indexado por SHA-256 em cache local; conversoes longas interrompidas retomam exatamente de onde pararam.
- **Empacotamento profissional (FFmpeg):** Exportacao em `.mp3`, `.wav` ou `.m4b` com marcadores de capitulos (`FFMETADATA1`) e normalizacao de volume (`loudnorm`).
- **Interface dupla:** Web App local (FastAPI + UI moderna com player embutido por capitulo) e CLI via `doc2audio`.

## Uso Rapido

```powershell
# Instalar dependencias
uv sync

# Iniciar a interface Web local (http://127.0.0.1:8000)
uv run doc2audio serve

# Converter um documento via CLI
uv run doc2audio convert "caminho/para/documento.pdf" --format m4b --voice pf_dora

# Listar vozes disponiveis
uv run doc2audio voices
```
