# Agrupamento personalizado

Fica em `config.json`, na pasta de dados (veja `estado`). Preserve todas as chaves e regras que já estiverem lá.

```json
{
  "regras": [
    { "padrao": "/trabalho/clientes/([^/]+)", "area": "Clientes", "sub": "\\1" },
    { "padrao": "/trabalho/suporte", "area": "Suporte", "sub": "@inferir" },
    { "padrao": "/faculdade(?:/([^/]+))?", "area": "Faculdade", "sub": "\\1", "minusculas": true }
  ],
  "inferir_cliente": { "pastas": ["~/trabalho/clientes"] }
}
```

- `padrao` é uma expressão regular aplicada à pasta da chamada, com barras `/`, sem diferenciar maiúsculas.
- A primeira regra que casar vence. O que nenhuma regra pegar segue o agrupamento automático.
- `sub` aceita os grupos do padrão (`\\1`). `""` deixa sem subprojeto.
- `"sub": "@inferir"` tenta descobrir o cliente pelos arquivos que a sessão tocou. As pastas de
  `inferir_cliente` dizem quais são os clientes: cada subpasta é um. Precisa de 3 toques e de um vencedor
  sem empate. O painel marca esses valores com `*`.
- `"area": "@sessao"` joga a chamada no projeto principal da sessão (útil para pastas temporárias).

Depois de editar, rode `atualizar` e confira no painel se os totais por projeto fazem sentido.
