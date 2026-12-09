---
name: tema
description: Veste o painel da OdometrIA com as cores e a fonte da pessoa, a partir do CSS ou das cores exportadas do Claude Design, do design system dela, de um DESIGN.md, do CSS do site ou de códigos de cor. Use quando pedirem "mudar as cores da OdometrIA", "usar minha marca no painel", "usar meu Claude Design", "tema do odometria" ou "voltar ao tema padrão".
---

# OdometrIA: tema

Responda no idioma de quem pediu. O destino é o `tema.css` indicado por
`python "${CLAUDE_PLUGIN_ROOT}/scripts/odometria.py" estado` (campo `tema`). Use `python3`, `python` ou `py`.

## Passos

1. Descubra as cores da pessoa no que ela indicar: um design system, um `DESIGN.md`, um arquivo CSS, o
   projeto atual ou códigos de cor colados. Se ela não indicar nada, pergunte. Não invente uma cor de marca.
   - **Claude Design:** peça que ela exporte ou copie do Claude Design o CSS (ou os códigos de cor e a fonte)
     e cole aqui. Se ela mandar só o link, peça o CSS ou os códigos de cor colados.
2. O arquivo novo passa a valer na próxima coleta, antes mesmo de a pessoa aprovar. Por isso, no começo de cada troca
   de tema, antes da primeira escrita, rode `tema --guardar`. Ele guarda o tema de agora para a volta. Depois de
   `--aprovar`, `--desistir` ou `--padrao`, uma nova troca começa aqui de novo.
   - `GUARDADO`: siga.
   - `PENDENTE`: já havia um tema guardado, e nada foi alterado. Mostre à pessoa as duas linhas que o comando
     imprimiu (atual e anterior), pergunte qual é o tema dela e rode `tema --guardar --manter atual` ou
     `tema --guardar --manter anterior`.

   Escreva o `tema.css` só com estes dois blocos e estas variáveis, todas as cores em `#rrggbb`:

```css
:root {
  --fundo: #fcfcfb; --cartao: #ffffff; --texto: #1c1c1a; --fraco: #5f5f5a; --linha: #e4e4df;
  --barra: #7a7d77; --opus: #2e7db8; --sonnet: #1f9e7a; --fable: #a87a15; --haiku: #8a5cc4;
  --outros: #c0504a; --aviso: #c2650a; --fonte: system-ui, "Segoe UI", sans-serif;
}
:root[data-theme="dark"] {
  --fundo: #1a1a19; --cartao: #222221; --texto: #ecece8; --fraco: #a9a9a2; --linha: #383835;
  --barra: #8f928c; --opus: #3a86c4; --sonnet: #25a886; --fable: #c08a1e; --haiku: #9e6dd6;
  --outros: #cc5f52; --aviso: #d97706;
}
```

   - Marca costuma ter 2 ou 3 cores. Use-as em `--opus`, `--sonnet` e `--barra`, e mantenha as demais séries
     do padrão se continuarem distinguíveis.
   - Fonte: só o nome de uma fonte instalada no computador. O painel não carrega nada da rede.
   - O modo escuro se escolhe, não se inverte.
3. Rode `tema`. Se voltar `RECUSADO`, ajuste o que a lista apontar e rode de novo. Quando uma cor da marca
   não passar, diga qual, por quê, e qual tom usou no lugar.
4. Rode `demo` para a pessoa ver o resultado com dados inventados e pergunte se ela aprova.
   - Se aprovar: rode `tema --aprovar` e depois `atualizar`.
   - Se desistir: rode `tema --desistir` e depois `atualizar`. Volta o tema guardado no passo 2.
   - Se pedir ajuste: reescreva o `tema.css` e volte ao passo 3. O tema guardado continua o mesmo.

Para voltar ao padrão, confirme antes, rode `tema --padrao` e depois `atualizar`.
