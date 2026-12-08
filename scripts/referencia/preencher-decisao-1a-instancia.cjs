// REFERÊNCIA: instruções de preenchimento da "Decisão de Julgamento - 1ª Instância" no editor do SEI.
//
// Não faz parte do Omnius e não roda pelo `omnius`. É o script do piloto (lote de 2026) que
// criou as decisões e as preencheu no editor com sucesso. O `incluir-documento --gravar`
// segue estes passos em Python (inclusao.preencher); este arquivo fica como a receita original.
//
// O que ele faz, na ordem:
//  1. Pesquisa o processo, abre Incluir Documento > Exibir todos os tipos e escolhe o tipo.
//  2. Confere processo e tipo no formulário Gerar Documento, marca Público e salva uma vez
//     (um arquivo-marca `gravacao-<digitos>` impede repetir o Salvar do mesmo processo).
//  3. No editor (popup), no "Corpo do Documento", preenche a tabela de identificação:
//       linha do número do processo -> rótulo PROCESSO, valor = número;
//       INTERESSADO = "AUTOR NÃO IDENTIFICADO"; CPF = "-------";
//       AUTO DE INFRAÇÃO -> rótulo TERMO DE EMBARGO (ou TERMOS, com apreensão), valor = termos;
//       UNIDADE DE CONSERVAÇÃO = nome da UC em maiúsculas.
//  4. Escreve os parágrafos depois da tabela: o que começa com aspas (“) vai em itálico
//     (descrição citada); "Equipe de Julgamento..." e "EJUNI/..." vão em negrito.
//  5. Põe em negrito cada menção "Termo de Embargo <n>" (e Apreensão/Destruição, se houver).
//  6. Confere que o corpo tem "DGEO" e a descrição em itálico, e salva.
//
// Entrada (JSON no stdin), montada em Python a partir da sessão do Omnius:
//   numero, id (id_procedimento), serie, tipo, url, controle, cookies,
//   termos, emb, apr, dest, uc, paragrafos[]
// PW_MODULE aponta para o módulo playwright do Node.

const fs=require('fs');
const path=require('path');
const {chromium}=require(process.env.PW_MODULE);
(async()=>{
 const cfg=JSON.parse(fs.readFileSync(0,'utf8'));
 const b=await chromium.launch({channel:'msedge',headless:false});
 const ctx=await b.newContext();await ctx.addCookies(cfg.cookies);
 const p=await ctx.newPage();p.setDefaultTimeout(60000);
 const report=m=>fs.appendFileSync(path.join(__dirname,'lote_resultado.log'),m+'\n');
 try{
 await p.goto(cfg.controle,{waitUntil:"domcontentloaded"});const q=p.locator('[name=txtPesquisaRapida]');await q.fill(cfg.numero);await q.press('Enter');
 await p.frameLocator('#ifrArvore').locator('#frmArvore').waitFor({state:'attached'});
 const frame=p.frames().find(f=>f.name()==='ifrArvore');if(!(await frame.content()).includes(cfg.numero))throw Error('Processo divergente');
 let painel;
 for(let i=0;i<24&&!painel;i++){
  for(const fr of p.frames()){
   const botao=fr.getByTitle('Incluir Documento',{exact:true}).first();
   if(await botao.isVisible().catch(()=>false)){await botao.click();painel=fr;break;}
  }
  if(!painel)await p.waitForTimeout(250);
 }
 if(!painel)throw Error('Botão Incluir Documento indisponível no processo.');
 painel=null;
 for(let i=0;i<40&&!painel;i++){for(const fr of p.frames()){if(await fr.locator('#frmDocumentoEscolherTipo').count()){painel=fr;break;}}if(!painel)await p.waitForTimeout(250);}
 if(!painel)throw Error('Seletor de tipo não abriu');
 await painel.locator('#hdnFiltroSerie').waitFor({state:'attached'});
 await Promise.all([painel.waitForNavigation({waitUntil:"domcontentloaded"}),painel.evaluate(()=>exibirSeries('T'))]);
 const item=painel.getByText(cfg.tipo,{exact:true});
 await item.waitFor({state:'attached'});
 if(!(await item.getAttribute('onclick')).includes('escolher('+cfg.serie+')'))throw Error('Tipo divergente');
 await Promise.all([painel.waitForNavigation({waitUntil:"domcontentloaded"}),item.evaluate(el=>el.click())]);
 const f=painel.locator('#frmDocumentoCadastro');await f.waitFor({state:'attached'});
 if(await f.locator('#hdnIdProcedimento').inputValue()!==cfg.id||await f.locator('#hdnIdSerie').inputValue()!==cfg.serie)throw Error('Cadastro divergente');
 if(await f.locator('#selUnidadesReabertura').isVisible())throw Error('SEI exige reabertura');
 await painel.locator('label[for=optPublico]:visible').first().click(); if(!await f.locator('#optPublico').isChecked())throw Error('Nível público não confirmado');
 const marker=path.join(__dirname,'gravacao-'+cfg.numero.replace(/\D/g,''));
 fs.writeFileSync(marker,cfg.numero,{flag:'wx'});
 const popup=ctx.waitForEvent('page',{timeout:65000});
 await painel.locator('#btnSalvar:visible').first().click();
 report(cfg.numero+' cadastro enviado');
 const ed=await popup;
 const body=ed.locator('[aria-label="Corpo do Documento"][contenteditable=true]');
 await body.waitFor({timeout:65000});
 if(!(await body.innerText()).includes(cfg.numero))throw Error('Corpo de outro processo');
 const tab=body.locator('table');
 for(const [rot,novo,val] of [[cfg.numero,'PROCESSO',cfg.numero],['INTERESSADO','INTERESSADO','AUTOR NÃO IDENTIFICADO'],['CPF','CPF','-------'],['AUTO DE INFRAÇÃO',cfg.apr?'TERMOS':'TERMO DE EMBARGO',cfg.termos],['UNIDADE DE CONSERVAÇÃO','UNIDADE DE CONSERVAÇÃO',cfg.uc.toUpperCase()]]){
 const row=tab.locator('tr').filter({hasText:rot});const cells=row.locator('td,th');
 if(await row.count()!==1||await cells.count()!==2)throw Error('Tabela inesperada: '+rot);
 await cells.nth(1).click();await ed.keyboard.insertText(val);
 if(novo!==rot){await cells.first().click();await ed.keyboard.press('Home');await ed.keyboard.press('Shift+End');await ed.keyboard.insertText(novo);}
 }
 await body.locator(':scope > p').last().click();await ed.keyboard.press('End');
 for(const [i,t] of cfg.paragrafos.entries()){
 if(i)await ed.keyboard.press('Enter');
 const ital=t.startsWith('“'), bold=t.startsWith('Equipe de Julgamento')||t.startsWith('EJUNI/');
 if(ital||bold)await ed.keyboard.press(ital?'Control+i':'Control+b');
 await ed.keyboard.insertText(t);
 if(ital||bold)await ed.keyboard.press(ital?'Control+i':'Control+b');
 }
 for(const trecho of ['Termo de Embargo '+cfg.emb,...(cfg.apr?['Termo de Apreensão '+cfg.apr,'Termo de Destruição/Inutilização '+cfg.dest]:[])]){
 for(let k=0;k<12;k++){
 const ok=await body.evaluate((root,t)=>{const w=document.createTreeWalker(root,NodeFilter.SHOW_TEXT);for(let n;n=w.nextNode();){const i=n.data.indexOf(t);if(i<0||n.parentElement.closest('strong,b'))continue;getSelection().setBaseAndExtent(n,i,n,i+t.length);return true;}return false;},trecho);
 if(!ok)break;await ed.keyboard.press('Control+b');
 }
 }
 if(!(await body.innerText()).includes('DGEO')||!(await body.locator('em,i').filter({hasText:cfg.paragrafos[1]}).count()))throw Error('Conferência da formatação falhou');
 await ed.getByRole('button',{name:'Salvar',exact:true}).click();await ed.waitForTimeout(2200);report(cfg.numero+' edição salva');

 }catch(e){report(cfg.numero+' etapa interrompida: '+String(e.message).split('\n').slice(0,4).join(' ').replace(/https?:\/\/\S+/g,'[SEI]'));}finally{await b.close();}
})().catch(()=>process.exitCode=1);

