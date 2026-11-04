/* UFA hook body, included at the end of the patched Winmain.cpp so it sees every class.
 * One loop pass of the game's own RunGame is one engine tick of 1/60 s of virtual time, and
 * eight ticks are one control step. The game itself runs unchanged between pump calls. */
#include <winsock2.h>
#include <string>

static SOCKET g_ufaSock = INVALID_SOCKET;
static std::string g_ufaRx, g_ufaEvents;
static int g_ufaEventCount = 0;
static unsigned long long g_ufaTicksTotal = 0;   /* ticks since process start, the virtual clock */
static int g_ufaTicksLeft = 0, g_ufaTick = 0, g_ufaWaiting = 0, g_ufaShooter = 0;
static unsigned char g_ufaKeyDown[256], g_ufaKeyFresh[256];
double g_ufaTurnRate = 0;   /* rad/s, signed, left positive */
static double g_ufaEpisodeTime = 0;
static int g_ufaDone = 0, g_ufaArena = 1, g_ufaDifficulty = 100, g_ufaMaxSteps = 0, g_ufaSteps = 0;
static int g_ufaStart = 0;
static SlotData seleneData;
static inline float ufmin(float a,float b){return a<b?a:b;}
static inline float ufmax(float a,float b){return a>b?a:b;}
static char g_ufaReason[32] = "";
NullRmCapture* g_nrmCapture = NULL;

/* ---- replaced links ---- */
SHORT UfaGetAsyncKeyState(int vk){
    vk &= 255;
    if(!g_ufaKeyDown[vk]) return 0;
    SHORT r = (SHORT)0x8000;
    if(g_ufaKeyFresh[vk]){ g_ufaKeyFresh[vk] = 0; r |= 1; }
    return r;
}
DWORD UfaTimeGetTime(void){ return (DWORD)(1000 + g_ufaTicksTotal * 1000 / 60); }
int UfaLogBox(const char* t){ FILE* f = fopen("ufa_boxes.log","a"); if(f){ fprintf(f,"%s\n",t); fclose(f);} return 1; }

/* ---- socket ---- */
static void UfaSend(const std::string& s){
    size_t o = 0; while(o < s.size()){ int n = send(g_ufaSock, s.data()+o, (int)(s.size()-o), 0); if(n <= 0) ExitProcess(0); o += n; }
}
static bool UfaReadLine(std::string& line){
    for(;;){
        size_t p = g_ufaRx.find('\n');
        if(p != std::string::npos){ line = g_ufaRx.substr(0,p); g_ufaRx.erase(0,p+1); return true; }
        char b[4096]; int n = recv(g_ufaSock, b, sizeof b, 0);
        if(n <= 0) return false;
        g_ufaRx.append(b, n);
    }
}
static double UfaNum(const std::string& s, const char* key, double dflt){
    std::string k = std::string("\"") + key + "\":";
    size_t p = s.find(k); if(p == std::string::npos) return dflt;
    return atof(s.c_str() + p + k.size());
}
static std::string UfaStr(const std::string& s, const char* key){
    std::string k = std::string("\"") + key + "\":\"";
    size_t p = s.find(k); if(p == std::string::npos) return "";
    size_t b = p + k.size(), e = s.find('"', b); return s.substr(b, e-b);
}

/* ---- events ---- */
static void UfaEvent(const char* type, const std::string& source, const std::string& target, double amount, bool hasAmount, const std::string& detail){
    char buf[512];
    char am[32]; if(hasAmount) sprintf(am,"%.4f",amount); else strcpy(am,"null");
    sprintf(buf,"%s{\"type\":\"%s\",\"tick\":%d,\"source\":\"%s\",\"target\":\"%s\",\"amount\":%s,\"detail\":\"%s\"}",
            g_ufaEventCount?",":"", type, g_ufaTick, source.c_str(), target.c_str(), am, detail.c_str());
    g_ufaEvents += buf; g_ufaEventCount++;
}
static std::string UfaName(int number){
    char b[32];
    if(number == 0) return "self";
    if(number > 0){ sprintf(b,"selene"); return b; }
    sprintf(b,"monster%d",-number); return b;
}
void UfaSetShooter(int s){ g_ufaShooter = s; }
void UfaShotFired(int player, double energyAfter){
    char d[64]; sprintf(d,"energy_after=%.1f",energyAfter);
    UfaEvent("weapon_fired", UfaName(player), "", 0, false, player==0? d : std::string(d)+" npc_shot");
}
void UfaMonsterHit(int shooter, int m, double before, double after, bool died){
    std::string src = UfaName(shooter), tgt = UfaName(m);
    const char* d = shooter == 0 ? "direct" : (shooter > 0 ? "direct by npc Selene, not agent" : "monster on monster, not agent");
    UfaEvent("hit", src, tgt, before-after, true, d);
    UfaEvent("damage_dealt", src, tgt, before-after, true, d);
    if(died) UfaEvent("kill", src, tgt, 0, false, d);
}
void UfaMonsterFell(int m){ UfaEvent("kill", "world", UfaName(m), 0, false, "hazard, fell off the world, not agent"); }
void UfaPlayerHit(int player, double before, double after, bool direct, int){
    if(player != 0) return;
    std::string src = direct ? UfaName(g_ufaShooter) : "world";
    if(direct && g_ufaShooter == 0) src = "self";
    UfaEvent("damage_taken", src, "self", before-after, true, direct ? "direct projectile" : "secondary explosion");
}
void UfaPickup(int player, int crts, int crls, int iT, int h, int e, int doc){
    char d[96]; sprintf(d,"credits=%d crystals=%d invis=%d health=%d energy=%d document=%d",crts,crls,iT,h,e,doc);
    UfaEvent("pickup", UfaName(player), "", 0, false, player==0? d : std::string(d)+" npc");
}

/* ---- screenshot ---- */
static void UfaTri(NullRmCapture* c, float* a, float* b, float* d, const unsigned char* col){
    int minx=(int)floor(ufmin(a[0],ufmin(b[0],d[0]))), maxx=(int)ceil(ufmax(a[0],ufmax(b[0],d[0])));
    int miny=(int)floor(ufmin(a[1],ufmin(b[1],d[1]))), maxy=(int)ceil(ufmax(a[1],ufmax(b[1],d[1])));
    if(minx<0)minx=0; if(miny<0)miny=0; if(maxx>=c->w)maxx=c->w-1; if(maxy>=c->h)maxy=c->h-1;
    float area=(b[0]-a[0])*(d[1]-a[1])-(b[1]-a[1])*(d[0]-a[0]); if(fabs(area)<1e-5) return;
    for(int y=miny;y<=maxy;y++) for(int x=minx;x<=maxx;x++){
        float px=x+.5f,py=y+.5f;
        float w0=((b[0]-px)*(d[1]-py)-(b[1]-py)*(d[0]-px))/area;
        float w1=((d[0]-px)*(a[1]-py)-(d[1]-py)*(a[0]-px))/area;
        float w2=1-w0-w1; if(w0<0||w1<0||w2<0) continue;
        float iz=w0*a[2]+w1*b[2]+w2*d[2]; int i=y*c->w+x;
        if(iz>c->z[i]){ c->z[i]=iz; c->rgb[i*3]=col[0]; c->rgb[i*3+1]=col[1]; c->rgb[i*3+2]=col[2]; }
    }
}
static bool UfaProject(NullRmCapture* c, const float* v, float* o){
    if(v[2] < 0.05f) return false;
    float f = c->w * 0.5f;                     /* field 1.0: half width at distance 1 */
    o[0] = c->w*0.5f + v[0]/v[2]*f; o[1] = c->h*0.5f - v[1]/v[2]*f; o[2] = 1.0f/v[2]; return true;
}
static void UfaClipTri(NullRmCapture* c, const float* p0, const float* p1, const float* p2, const unsigned char* col){
    const float* in[3]={p0,p1,p2}; float out[4][3]; int n=0; const float nearz=0.05f;
    for(int i=0;i<3;i++){ const float* a=in[i]; const float* b=in[(i+1)%3];
        if(a[2]>=nearz){ memcpy(out[n++],a,12); }
        if((a[2]>=nearz)!=(b[2]>=nearz)){ float t=(nearz-a[2])/(b[2]-a[2]); for(int k=0;k<3;k++) out[n][k]=a[k]+t*(b[k]-a[k]); n++; } }
    float s[4][3]; for(int i=0;i<n;i++) if(!UfaProject(c,out[i],s[i])) return;
    for(int i=2;i<n;i++) UfaTri(c,s[0],s[i-1],s[i],col);
}
void NullRmDrawFrame(NullRmFrame* cam, NullRmFrame* f, const NullRmMat& parentWorld){
    NullRmCapture* c = g_nrmCapture;
    NullRmMat world = nrm_mul(f->local, parentWorld);
    NullRmMat view = nrm_inv(cam->World());
    NullRmMat wv = nrm_mul(world, view);
    for(size_t vi=0; vi<f->vis.size(); vi++){
        NullRmObject* o = f->vis[vi];
        if(o->kind == NRM_MESH){
            NullRmMeshBuilder* m = (NullRmMeshBuilder*)o;
            std::vector<float> t(m->v.size());
            for(size_t i=0;i<m->v.size();i+=3) nrm_apply(wv,&m->v[i],&t[i]);
            for(size_t fi=0;fi<m->faces.size();fi++){
                NullRmFace* fc=m->faces[fi]; if(fc->idx.size()<3) continue;
                const float* A=&t[fc->idx[0]*3]; const float* B=&t[fc->idx[1]*3]; const float* C=&t[fc->idx[2]*3];
                float ux=B[0]-A[0],uy=B[1]-A[1],uz=B[2]-A[2],vx=C[0]-A[0],vy=C[1]-A[1],vz=C[2]-A[2];
                float nx=uy*vz-uz*vy,ny=uz*vx-ux*vz,nz=ux*vy-uy*vx; float nl=sqrtf(nx*nx+ny*ny+nz*nz); if(nl<1e-9f) continue;
                float shade=0.7f+0.3f*fabsf(nz/nl);
                float r=fc->r,g=fc->g,b=fc->b; int v0=fc->idx[0]; if(m->vcol[v0*3]>=0){r=m->vcol[v0*3];g=m->vcol[v0*3+1];b=m->vcol[v0*3+2];}
                unsigned char col[3]={(unsigned char)(ufmin(1.f,r*shade)*255),(unsigned char)(ufmin(1.f,g*shade)*255),(unsigned char)(ufmin(1.f,b*shade)*255)};
                for(size_t k=2;k<fc->idx.size();k++) UfaClipTri(c,A,&t[fc->idx[k-1]*3],&t[fc->idx[k]*3],col);
            }
        } else if(o->kind == NRM_TEXTURE){
            NullRmTexture* tx=(NullRmTexture*)o; float zero3[3]={0,0,0},p[3],s[3]; nrm_apply(wv,zero3,p);
            if(tx->w==0 || !UfaProject(c,p,s)) continue;
            float px = c->w*0.5f/p[2];                 /* a decal is one world unit wide */
            int sw=(int)(px*1.0f)+1, sh=sw;
            int x0=(int)(s[0]-sw*(float)tx->ox/tx->w), y0=(int)(s[1]-sh*(float)tx->oy/tx->h);
            for(int y=0;y<sh;y++) for(int x=0;x<sw;x++){
                int X=x0+x,Y=y0+y; if(X<0||Y<0||X>=c->w||Y>=c->h) continue;
                int i=Y*c->w+X; if(s[2]<=c->z[i]) continue;
                const unsigned char* q=&tx->rgba[((y*tx->h/sh)*tx->w+(x*tx->w/sw))*4]; if(!q[3]) continue;
                c->z[i]=s[2]; c->rgb[i*3]=q[0]; c->rgb[i*3+1]=q[1]; c->rgb[i*3+2]=q[2];
            }
        }
    }
    for(size_t i=0;i<f->kids.size();i++) NullRmDrawFrame(cam,f->kids[i],world);
}
HRESULT NullRmLoadBmp(const char* path, NullRmTexture* t){
    FILE* f=fopen(path,"rb"); if(!f) return D3DRMERR_FILENOTFOUND;
    fseek(f,0,SEEK_END); long n=ftell(f); fseek(f,0,SEEK_SET);
    std::vector<unsigned char> b(n); fread(&b[0],1,n,f); fclose(f);
    if(n<54 || b[0]!='B') return 0;
    int off=*(int*)&b[10], hs=*(int*)&b[14], w=*(int*)&b[18], h=*(int*)&b[22], bpp=*(unsigned short*)&b[28];
    if((bpp!=8 && bpp!=24) || w<=0) return 0;
    int ah=h<0?-h:h, stride=((w*bpp+31)/32)*4; t->w=w; t->h=ah; t->rgba.resize(w*ah*4);
    const unsigned char* pal=&b[14+hs];
    for(int y=0;y<ah;y++) for(int x=0;x<w;x++){
        int sy=h>0?ah-1-y:y; const unsigned char* s=&b[off+sy*stride]; unsigned char* d=&t->rgba[(y*w+x)*4];
        if(bpp==8){ const unsigned char* q=pal+4*s[x]; d[0]=q[2];d[1]=q[1];d[2]=q[0]; } else { d[0]=s[x*3+2];d[1]=s[x*3+1];d[2]=s[x*3]; }
        d[3]=(d[0]||d[1]||d[2])?255:0;
    }
    return 0;
}
static void UfaScreenshot(const char* path){
    NullRmCapture c; c.w=640; c.h=480; c.z.assign(640*480,0.f); c.rgb.resize(640*480*3);
    for(int i=0;i<640*480;i++){ c.rgb[i*3]=(unsigned char)(scene->bg[0]*255); c.rgb[i*3+1]=(unsigned char)(scene->bg[1]*255); c.rgb[i*3+2]=(unsigned char)(scene->bg[2]*255); }
    D3DVALUE keep=dTime; dTime=0; g_nrmCapture=&c; theWorld->Render(); g_nrmCapture=NULL; dTime=keep;
    FILE* f=fopen(path,"wb"); if(!f) return;
    fprintf(f,"P6\n640 480\n255\n"); fwrite(&c.rgb[0],1,c.rgb.size(),f); fclose(f);
}

/* ---- state ---- */
static bool UfaLos(double x1,double z1,double x2,double z2){
    /* the game's own test: does any crystal stand on this line? */
    return !CrystalIntersectsLine((D3DVALUE)x1,(D3DVALUE)z1,(D3DVALUE)x2,(D3DVALUE)z2);
}
static std::string UfaState(){
    Player& p = theWorld->m_Players[0];
    char b[1024]; std::string s;
    double ang = p.UfaAngle()*180.0/3.14159265358979; if(ang>180) ang-=360;
    sprintf(b,"{\"tick\":%d,\"game_time_s\":%.4f,\"x\":%.4f,\"z\":%.4f,\"y\":%.4f,\"yaw\":%.3f,\"hp\":%.3f,\"energy\":%.3f,\"reload\":%.3f,\"armor\":%.3f,"
              "\"crystals\":%d,\"credits\":%d,\"invis_s\":%.2f,\"invisible\":%d,\"levitating\":%d,\"falling\":%d,\"score\":%lu,\"dead\":%d,"
              "\"live\":%d,\"deadm\":%d,\"mstart\":%d,\"extent\":%.1f,\"rr\":%.3f,\"arena\":%d,\"difficulty\":%d,\"done\":%d,\"reason\":\"%s\",\"actors\":[",
            g_ufaTick,(double)g_playTime,p.ShowLocX(),p.ShowLocZ(),theWorld->ShowCameraY(),ang,p.ShowHealth(),p.ShowEnergy(),p.UfaReload(),p.ShowArmor(),
            p.ShowCrystals(),p.ShowCredits(),p.ShowInvisTime(),p.IsInvisible()?1:0,p.IsLevitating()?1:0,p.IsFalling()?1:0,(unsigned long)p.ShowScore(),p.IsDead()?1:0,
            theWorld->ShowLiveMonsters(),theWorld->ShowDeadMonsters(),g_ufaStart,theWorld->ShowAreaExtent(),theWorld->ShowRenderRadius(),g_ufaArena,g_difficultyLevel,g_ufaDone,g_ufaReason);
    s = b;
    double ex=p.ShowLocX(), ez=p.ShowLocZ(); int first=1;
    for(Monster* m=theWorld->GetFirstMonster(); m; m=theWorld->GetNextMonster(m)){
        double x=m->ShowPosX(), z=m->ShowPosZ(); bool alive = m->IsAlive() && x<10000;
        sprintf(b,"%s{\"n\":%d,\"x\":%.3f,\"z\":%.3f,\"y\":%.3f,\"hp\":%.2f,\"a\":%d,\"los\":%d,\"r\":%.3f,\"boss\":%d}",first?"":",",-m->ShowMonsterNumber(),x,z,m->UfaPosY(),m->UfaHealth(),alive?1:0,alive&&UfaLos(ex,ez,x,z)?1:0,m->ShowRadius(),m->ShowBossType());
        s += b; first=0;
    }
    if(maxPlayers>1){ Player& q=theWorld->m_Players[1]; double x=q.ShowLocX(),z=q.ShowLocZ(); bool alive=!q.IsDead()&&x<10000;
        sprintf(b,"%s{\"n\":0,\"x\":%.3f,\"z\":%.3f,\"y\":%.3f,\"hp\":%.2f,\"a\":%d,\"los\":%d,\"r\":1.3,\"boss\":0}",first?"":",",x,z,q.ShowLocY(),q.ShowHealth(),alive?1:0,alive&&UfaLos(ex,ez,x,z)?1:0); s+=b; }
    s += "],\"events\":["; s += g_ufaEvents; s += "]}\n";
    g_ufaEvents.clear(); g_ufaEventCount=0;
    return s;
}

/* ---- episode: the tail of the upstream GetUserInput, without the menus ---- */
static void UfaReset(int seed){
    if(theWorld != NULL){ delete theWorld; theWorld = NULL; }
    srand((unsigned)seed);
    g_ufaEpisodeTime = 0; g_ufaTick = 0; g_ufaSteps = 0; g_ufaDone = 0; g_ufaReason[0] = 0; g_ufaEvents.clear(); g_ufaEventCount = 0;
    memset(g_ufaKeyDown,0,256); memset(g_ufaKeyFresh,0,256); g_ufaTurnRate = 0;
    g_difficultyLevel = (SHORT)g_ufaDifficulty;
    g_ufaTicksTotal = 0;     /* the clock restarts, so the 16 and 17 ms ticks fall the same way every episode */
    history1 = history2 = history3 = 0;
    g_playTime = zero; g_Scounter = 0; b_UsingCheatcode = false;
    theWorld = new World();
    theWorld->SetRenderRadius(1);
    SHORT arena = (SHORT)g_ufaArena;
    bSeleneIsFree = false;
    if(!theWorld->Load(arena)) { UfaSend("{\"error\":\"World::Load failed\"}\n"); ExitProcess(3); }
    theWorld->ReadPlayerStats(slotLastPlayed);
    theWorld->SetGeneticData(1, arena);
    theWorld->SetGeneticData(2, arena);
    theWorld->SetGeneticData(3, arena);
    theWorld->m_Players[0].SetSeleneData(seleneData);
    if(maxPlayers > 1) theWorld->m_Players[1].SetSeleneData(seleneData);
    bGameOver=false; bStartup=false; bIsPaused=false; bIsActive=true;
    bPlayerHasWon=false; bPlayerHasLost=false; bPlayerHasFallen=false; bPlayerIsOutnumbered=false;
    bOfferToReadOrSellDocument=false; bReadDocument=false; bShowStartMenu=false; bUseKeyboard=true;
    theWorld->SetLastTime(UfaTimeGetTime()-16);
    theWorld->SetMessageNumber(0);
    g_ufaStart = theWorld->ShowLiveMonsters();
}
static void UfaSetAction(const std::string& s){
    int move=(int)UfaNum(s,"move",0), turn=(int)UfaNum(s,"turn",0);
    static const int mk[5][2]={{0,0},{VK_NUMPAD8,0},{VK_NUMPAD2,0},{VK_NUMPAD4,0},{VK_NUMPAD6,0}};
    g_ufaKeyDown[VK_NUMPAD8]=g_ufaKeyDown[VK_NUMPAD2]=g_ufaKeyDown[VK_NUMPAD4]=g_ufaKeyDown[VK_NUMPAD6]=0;
    if(move>=1&&move<=4) g_ufaKeyDown[mk[move][0]]=1;
    g_ufaKeyDown[VK_CONTROL]=(int)UfaNum(s,"fire",0)?1:0;
    g_ufaKeyDown[VK_F7]=(int)UfaNum(s,"jump",0)?1:0;
    /* use: drop a bomb crystal when carrying one, otherwise convert energy to health */
    int use=(int)UfaNum(s,"use",0), hasC=theWorld->m_Players[0].ShowCrystals()>0;
    if(use && hasC && !g_ufaKeyDown[VK_F6]) g_ufaKeyFresh[VK_F6]=1;
    g_ufaKeyDown[VK_F6]=(use && hasC)?1:0; g_ufaKeyDown[VK_F4]=(use && !hasC)?1:0;
    /* contract yaw per control step, as a rate. The shipped keyboard and joystick path clamps it. */
    static const double deg[5]={0,9.2,-9.2,27.5,-27.5};
    double rate=deg[turn>=0&&turn<5?turn:0]*3.14159265358979/180.0*7.5;
    /* contract 1.1 look: the step's yaw delta as a rate, applied by Player::Turn on each of
       the eight ticks (angle += rate * dTime), never one snap. Positive is left, as in the
       game. The view never pitches, so dpitch is ignored. The same shipped cap applies. */
    double look=UfaNum(s,"look_dyaw",1e30);
    if(look<1e29) rate=look*3.14159265358979/180.0/(8.0/60.0);
    double cap=TURNRUNSPEED*theWorld->m_Players[0].ShowRunspeed();
    if(rate>cap) rate=cap; if(rate<-cap) rate=-cap;
    g_ufaTurnRate=rate;
}
static void UfaCheckEnd(){
    if(g_ufaDone) return;
    Player& p=theWorld->m_Players[0]; const char* r=NULL;
    if(bPlayerHasWon) r="arena_won";
    else if(p.ShowHealth()<0) r="player_dead";
    else if(p.IsFalling()) r="fell_off_world";
    else if(bPlayerIsOutnumbered) r="outnumbered";
    else if(g_ufaMaxSteps>0 && g_ufaSteps>=g_ufaMaxSteps) r="step_limit";
    if(r){
        g_ufaDone=1; strcpy(g_ufaReason,r);
        if(bPlayerHasWon){ UfaEvent("objective","self","arena",0,false,"win condition, dead > 0.75 * ever born"); UfaEvent("round_end","","",0,false,r); }
        else { if(strcmp(r,"step_limit")) UfaEvent("death","","self",0,false,r); UfaEvent("round_end","","",0,false,r); }
    }
}

void UfaPump(void){
    if(g_ufaTicksLeft > 0 && !bIsActive){
        /* a document pickup stops the game for a read or sell screen. Sell it, as a player can. */
        if(bOfferToReadOrSellDocument){ g_ufaKeyDown[VK_F6]=1; g_ufaKeyFresh[VK_F6]=1; }
        return;
    }
    if(g_ufaTicksLeft > 0){
        g_ufaTicksLeft--; g_ufaTick++; g_ufaTicksTotal++; g_ufaEpisodeTime += 1.0/60.0;
        return;
    }
    for(;;){
        /* a control step just finished, or nothing has started yet */
        if(g_ufaWaiting == 1){
            g_ufaKeyDown[VK_F6]=0;
            g_ufaSteps++; UfaCheckEnd();
            UfaSend(UfaState());
            g_ufaWaiting = 0;
        }
        std::string line;
        if(!UfaReadLine(line)) ExitProcess(0);
        std::string cmd = UfaStr(line,"cmd");
        if(cmd == "step"){
            if(g_ufaDone){ g_ufaTick += 8; g_ufaEpisodeTime += 8.0/60.0; g_ufaWaiting = 1; g_ufaSteps--; continue; }
            UfaSetAction(line);
            g_ufaTicksLeft = 7; g_ufaWaiting = 1;   /* this pass is the first of eight */
            g_ufaTick++; g_ufaTicksTotal++; g_ufaEpisodeTime += 1.0/60.0;
            return;
        } else if(cmd == "reset"){
            g_ufaArena = (int)UfaNum(line,"arena",1); g_ufaDifficulty = (int)UfaNum(line,"difficulty",100);
            g_ufaMaxSteps = (int)UfaNum(line,"max_steps",0);
            UfaReset((int)UfaNum(line,"seed",1));
            UfaEvent("round_start","","",0,false,"arena");
            UfaSend(UfaState());
        } else if(cmd == "shot"){
            UfaScreenshot(UfaStr(line,"path").c_str());
            UfaSend("{\"ok\":true}\n");
        } else if(cmd == "close"){
            ExitProcess(0);
        }
    }
}

int UfaMain(void){
    WSADATA w; WSAStartup(MAKEWORD(2,2),&w);
    const char* ps = getenv("UFA_PORT"); int port = ps ? atoi(ps) : 40240;
    SOCKET srv = socket(AF_INET,SOCK_STREAM,0); struct sockaddr_in a; memset(&a,0,sizeof a);
    a.sin_family=AF_INET; a.sin_port=htons((u_short)port); a.sin_addr.s_addr=htonl(INADDR_LOOPBACK);
    if(bind(srv,(sockaddr*)&a,sizeof a)!=0 || listen(srv,1)!=0) return 2;
    g_ufaSock = accept(srv,NULL,NULL); closesocket(srv);
    int one=1; setsockopt(g_ufaSock,IPPROTO_TCP,TCP_NODELAY,(char*)&one,sizeof one);

    /* the start of the upstream InitGameApp, without the window */
    D3DVALUE rr = (D3DVALUE)60;
    for(int i=0;i<6;i++){ nameNumber[i]=NULL; quoteNumber[i]=NULL; }
    for(int i=0;i<80;i++) g_documentBuffer[i]=NULL;
    if(name==NULL) name=(char*)calloc(32,1);
    if(quote==NULL) quote=(char*)calloc(64,1);
    ReadPreferences(bUseKeyboard, rr, g_distantCrystalFactor, g_difficultyLevel);
    ReadPreferences(rr, g_distantCrystalFactor, g_difficultyLevel, g_TargetFramerate, g_ExplosionScaleFactor);
    Direct3DRMCreate(&lpD3DRM);
    g_lpD3DRMDevice = new NullRmDevice();
    lpD3DRM->CreateFrame(NULL,&scene);
    lpD3DRM->CreateFrame(scene,&camera);
    lpD3DRM->CreateViewport(g_lpD3DRMDevice,camera,0,0,640,480,&lpD3DRMViewport);
    slotLastPlayed = 0;
    ReadSelenePreferences(seleneData);
    if(!SetScene()){ UfaLogBox("SetScene failed"); return 3; }
    for(;;){
        RunGame();                      /* never returns in normal use: UfaPump owns the exit */
        if(theWorld==NULL) return 0;
    }
}
