"""OCR dos PDFs que vieram só com imagem (status sem_texto), com o ocrmypdf em
Docker: Tesseract com português, sem instalar nada no Windows.

O PDF com a camada de texto fica ao lado do original (<nome>.ocr.pdf) e o texto
substitui o .txt, marcado por página como nos PDFs que já vinham com texto.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

from .documentos import MIN_CARACTERES_POR_PAGINA, texto_pdf

IMAGEM = "jbarlow83/ocrmypdf"


def rodar(pasta: Path, arquivo: str, timeout: int = 3600) -> Path:
    """OCR de pasta/arquivo; devolve o caminho do PDF com texto."""
    saida = arquivo.removesuffix(".pdf") + ".ocr.pdf"
    comando = [
        "docker", "run", "--rm", "-v", f"{pasta.resolve()}:/data", IMAGEM,
        "-l", "por", "--skip-text", "--rotate-pages", "--output-type", "pdf",
        "--optimize", "0", f"/data/{arquivo}", f"/data/{saida}",
    ]
    r = subprocess.run(comando, capture_output=True, text=True, timeout=timeout,
                       encoding="utf-8", errors="replace")
    if r.returncode != 0 or not (pasta / saida).exists():
        raise RuntimeError(f"ocrmypdf saiu com {r.returncode}: {r.stderr.strip()[-400:]}")
    return pasta / saida


def ocr_arquivo(pasta: Path, arquivo: str, texto: str) -> tuple[str, int, int]:
    """Roda o OCR e grava o texto em pasta/texto. Devolve status, páginas e caracteres."""
    pdf = rodar(pasta, arquivo)
    conteudo, paginas, caracteres = texto_pdf(pdf.read_bytes())
    (pasta / texto).write_text(conteudo, encoding="utf-8")
    status = "ok_ocr" if caracteres >= MIN_CARACTERES_POR_PAGINA * paginas / 4 else "sem_texto"
    return status, paginas, caracteres
