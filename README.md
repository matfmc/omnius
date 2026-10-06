# Omnius

Crawler e scraper de dados do SEI (Sistema Eletrônico de Informações) do ICMBio:
navega pelos processos e documentos e extrai os dados para uso em análises e
em outros sistemas do ICMBio.

## Situação

Projeto recém-iniciado. Stack, escopo da coleta e destino dos dados ainda a definir.

## Ambiente local

As variáveis ficam no `.env`, fora do git, gerado a partir do 1Password (item
`omnius`, cofre `Desenvolvimento`, seção `dev`):

```powershell
montar-env.ps1
```

O `.env.example` lista as variáveis esperadas, sem valores.

## Dados

O SEI tem dado pessoal (nomes, CPF, endereços). Nada do que o crawler baixa
entra no git: as pastas de saída estão no `.gitignore`.
