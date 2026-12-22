import {registerPage, init, bootstrapAuth, refreshBadges, render, get, state} from './core.js';
import {initCopilot} from './copilot.js';
import indexPage from './pages/index.js';
import workbenchPage from './pages/workbench.js';
import meshPage from './pages/mesh.js';
import defectPage from './pages/defect.js';
import chatPage from './pages/chat.js';
import datasetsPage from './pages/datasets.js';
import smallModelsPage from './pages/small-models.js';
import knowledgePage from './pages/knowledge.js';
import memoryPage from './pages/memory.js';
import toolsPage from './pages/tools.js';
import governancePage from './pages/governance.js';

registerPage('index', indexPage);
registerPage('workbench', workbenchPage);
registerPage('mesh', meshPage);
registerPage('defect', defectPage);
registerPage('chat', chatPage);
registerPage('datasets', datasetsPage);
registerPage('small-models', smallModelsPage);
registerPage('knowledge', knowledgePage);
registerPage('memory', memoryPage);
registerPage('tools', toolsPage);
registerPage('governance', governancePage);

(async function(){
  init();
  initCopilot();
  try{
    await bootstrapAuth();
    const sv=await get('/services'); state.services=sv.items||[];
    await refreshBadges();
  }catch(e){ console.error(e); }
  await render();
  setInterval(()=>refreshBadges().catch(()=>{}),15000);
})();
