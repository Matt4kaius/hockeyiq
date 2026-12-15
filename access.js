export class ApiError extends Error {
  constructor(message,status) {super(message); this.status=status;}
}

export async function api(path,method='GET',body) {
  const response=await fetch('/api/'+path,body===undefined ? {method, cache:'no-store'} :
    {method,cache:'no-store',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  const result=await response.json();
  if(!response.ok) throw new ApiError(result.error,response.status);
  return result;
}

const database = () => new Promise((resolve,reject)=>{
  const request=indexedDB.open('hockeyiq',1);
  request.onupgradeneeded=()=>request.result.createObjectStore('workspace');
  request.onsuccess=()=>resolve(request.result);
  request.onerror=()=>reject(request.error);
});

async function cache(method,value) {
  const db=await database();
  try {
    return await new Promise((resolve,reject)=>{
      const tx=db.transaction('workspace',method==='get'?'readonly':'readwrite');
      const store=tx.objectStore('workspace');
      const request=method==='put'?store.put(value,'current'):store[method]('current');
      tx.oncomplete=()=>resolve(request.result);
      tx.onabort=()=>reject(tx.error);
    });
  } finally {db.close();}
}

export const loadCache=()=>cache('get');
export const saveCache=(workspace,pending=false)=>cache('put',{workspace,pending});
export const clearCache=()=>cache('delete');
export const offlineAllowed=()=>localStorage.getItem('hockeyiq-offline')==='enabled';
