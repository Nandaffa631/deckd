// Cycle-counting ATmega328P simulator with ST7789 (SPI) + SSD1306 (I2C) models.
// Purpose: measure firmware timing and render the two displays without hardware.
#include <stdint.h>
#include <string.h>
#include <stdlib.h>
typedef uint8_t u8; typedef uint16_t u16; typedef uint32_t u32; typedef uint64_t u64;
#define RAMEND 0x8FF
static u16 fl[0x4000]; static u8 m[0x900]; static u32 pc; static u64 cyc; static u8 sr; // sr bits CZNVSHTI
static u16 minsp; static u64 t0base; static int t0ovf; static u8 eep[1024];
enum {C,Z,N,V,S,H,T,I};
#define SPw (*(u16*)&m[0x5D])
// ---- uart
#define QN 262144
static u8 rxq[QN]; static u64 rxqt[QN]; static u32 rxh, rxt; static u64 rxbusy;
static u8 fifo[2]; static int fifon; static u8 txq[QN]; static u64 txqt[QN]; static u32 txh, txt;
static u64 tx_done; static int tx_shift=0, tx_hold=0; static u8 tx_sh, tx_hd;
u32 st_overrun, st_rxbytes, st_wcol, st_badop, st_badaddr; u32 st_badpc;
// ---- spi/tft
static u64 spi_done; static int spi_active, spi_read; static u8 spi_b; static int spif;
u16 tft_fb[320*240]; static u8 tcmd; static int tn; static u8 targ[16]; static u16 xs,xe,ys,ye,cx,cy; static int hi; static u8 hib; u8 tft_madctl;
u32 tft_pixels, spi_bytes; u16 tft_vscsad; 
// pixel write log
u16 tft_touched[4]; // bbox
// ---- twi/oled
static u64 twi_at; static int twi_op; static int tw_state; u8 oled_fb[1024]; static u8 op,oc; static int ophase; static u8 octrl; static u8 oarg; static u8 ocs=0,oce=127,ops=0,ope=7; static u8 ocq[3]; static int ocn, ocneed; static u8 omode=2; u32 twi_bytes; static int sel; u8 oled_contrast; u8 oled_on;
static u8 pind_in=0xFF;
// ---- marks: cycle stamps on GPIOR0 writes
u64 marks[65536]; u8 markv[65536]; u32 nmarks;
void sim_reset(void){ pc=0;cyc=0;sr=0;memset(m,0,sizeof m);SPw=RAMEND;minsp=RAMEND;rxh=rxt=txh=txt=0;fifon=0;rxbusy=0;tx_shift=tx_hold=0;spi_active=spif=spi_read=0;twi_op=0;m[0xC0]=0x20;m[0xBC]=0;m[0xB9]=0xF8;st_overrun=st_rxbytes=st_wcol=st_badop=0;t0base=0;t0ovf=0;tn=0;hi=0;xs=ys=0;xe=319;ye=239;pind_in=0xFF;nmarks=0;tft_pixels=spi_bytes=twi_bytes=0;
  ocs=0;oce=127;ops=0;ope=7;op=oc=0;omode=2;ocn=ocneed=0;}
void sim_load(const u8*b,int n){ memset(fl,0xFF,sizeof fl); memcpy(fl,b,n); memset(eep,0xFF,sizeof eep); srand(1); for(int i=0;i<320*240;i++)tft_fb[i]=0xF81F; for(int i=0;i<1024;i++)oled_fb[i]=0xAA; sim_reset(); }
u64 sim_cycles(void){return cyc;} int sim_minsp(void){return minsp;} int sim_sp(void){return SPw;} void sim_minsp_reset(void){minsp=SPw;}
u8* sim_mem(void){return m;} u8* sim_eep(void){return eep;} u16* sim_fb(void){return tft_fb;} u8* sim_oled(void){return oled_fb;} int sim_pc(void){return pc*2;}
void sim_pin(int pin,int level){ if(level)pind_in|=1<<pin; else pind_in&=~(1<<pin); if((m[0x68]&4)&&(m[0x6D]>>pin&1))m[0x3B]|=4;} 
void sim_uart_in(const u8*b,int n,u64 at){ for(int i=0;i<n;i++){ rxq[rxh%QN]=b[i]; rxqt[rxh%QN]=at; rxh++; } }
int sim_uart_out(u8*b,u64*t,int max){int n=0;while(txt!=txh&&n<max){b[n]=txq[txt%QN];t[n]=txqt[txt%QN];txt++;n++;}return n;}
int sim_uart_pending(void){return rxh-rxt;}
static u32 bitcyc(void){ u32 ub=(m[0xC5]<<8|m[0xC4])+1; return ub*((m[0xC0]&2)?8:16);} 
static void tpix(u16 c){ if(cx<320&&cy<240) tft_fb[cy*320+cx]=c; tft_pixels++; if(cx<tft_touched[0])tft_touched[0]=cx; if(cx>tft_touched[2])tft_touched[2]=cx; if(cy<tft_touched[1])tft_touched[1]=cy; if(cy>tft_touched[3])tft_touched[3]=cy; if(++cx>xe){cx=xs; if(++cy>ye)cy=ys;} }
static void tbyte(u8 b){ spi_bytes++; if(m[0x25]&4)return; /*CS high*/ if(!(m[0x25]&2)){tcmd=b;tn=0;hi=0;if(b==0x2C){cx=xs;cy=ys;}return;}
  if(tcmd==0x2C||tcmd==0x3C){ if(!hi){hib=b;hi=1;}else{hi=0;tpix(hib<<8|b);} return;}
  if(tn<16)targ[tn]=b; tn++;
  if(tcmd==0x2A&&tn==4){xs=targ[0]<<8|targ[1];xe=targ[2]<<8|targ[3];} if(tcmd==0x2B&&tn==4){ys=targ[0]<<8|targ[1];ye=targ[2]<<8|targ[3];}
  if(tcmd==0x36&&tn==1)tft_madctl=b; if(tcmd==0x37&&tn==2)tft_vscsad=targ[0]<<8|targ[1]; }
static int need(u8 c){switch(c){case 0x20:case 0x81:case 0xD5:case 0xA8:case 0xD3:case 0x8D:case 0xDA:case 0xD9:case 0xDB:return 1;case 0x21:case 0x22:return 2;}return 0;}
static void ocmd(u8 c){ if(ocneed){ocq[ocn++]=c;if(ocn<=ocneed)return; u8 k=ocq[0]; if(k==0x20)omode=ocq[1]&3; if(k==0x21){ocs=ocq[1]&127;oce=ocq[2]&127;oc=ocs;} if(k==0x22){ops=ocq[1]&7;ope=ocq[2]&7;op=ops;} if(k==0x81)oled_contrast=ocq[1]; ocneed=0;return;}
  int k=need(c); if(k){ocq[0]=c;ocn=1;ocneed=k;return;} if(c<0x10)oc=(oc&0xF0)|c; else if(c<0x20)oc=(oc&0x0F)|((c&7)<<4); else if((c&0xF8)==0xB0)op=c&7; else if(c==0xAF)oled_on=1; else if(c==0xAE)oled_on=0; }
static void odata(u8 d){ oled_fb[op*128+oc]=d; if(omode==0){ if(oc==oce){oc=ocs; op=(op==ope)?ops:op+1;} else oc=(oc+1)&127; } else oc=(oc+1)&127; }
static void obyte(u8 b){ twi_bytes++; if(ophase==0){sel=((b>>1)==0x3C)&&!(b&1);ophase=1;return;} if(!sel)return; if(ophase==1){octrl=b;ophase=2;return;} if(octrl&0x40){odata(b); if(octrl&0x80)ophase=1;} else {ocmd(b); if(octrl&0x80)ophase=1;} }
static u32 scl(void){ static const int p[4]={1,4,16,64}; return 16+2*m[0xB8]*p[m[0xB9]&3]; }
static u64 nextev;
static void t0sync(void){ if((m[0x45]&7)==0){t0base=cyc;return;} static const int ps[8]={0,1,8,64,256,1024,0,0}; u32 per=ps[m[0x45]&7]; u64 d=(cyc-t0base)/per; if(d){ u32 v0=m[0x46],v=v0+(u32)d; if(v>255)m[0x35]|=1; {u32 c=m[0x47]; if((c>v0&&c<=v)||(c+256>v0&&c+256<=v))m[0x35]|=2;} m[0x46]=v; t0base+=d*per; } }
static void events(void){
  nextev=cyc+200; // timer polled often enough
  t0sync(); { static const int ps[8]={0,1,8,64,256,1024,0,0}; u32 per=ps[m[0x45]&7]; if(per){u64 n=t0base+(256-m[0x46])*(u64)per; if(n<nextev)nextev=n; int c=m[0x47]-m[0x46]; if(c<=0)c+=256; n=t0base+c*(u64)per; if(n<nextev)nextev=n;} }
  if(rxt!=rxh && (m[0xC1]&0x10)){ u64 st=rxqt[rxt%QN]; u32 bc=bitcyc()*10; if(st<rxbusy)st=rxbusy; if(cyc>=st+bc){ st_rxbytes++; if(fifon<2)fifo[fifon++]=rxq[rxt%QN]; else st_overrun++; rxt++; rxbusy=st+bc; m[0xC0]|=0x80; nextev=cyc; } else if(st+bc<nextev)nextev=st+bc; }
  if(tx_shift){ if(cyc>=tx_done){ txq[txh%QN]=tx_sh; txqt[txh%QN]=tx_done; txh++; tx_shift=0; if(tx_hold){tx_hold=0;tx_sh=tx_hd;tx_shift=1;tx_done+=bitcyc()*10;m[0xC0]|=0x20;}else m[0xC0]|=0x40; nextev=cyc;} else if(tx_done<nextev)nextev=tx_done; }
  if(spi_active){ if(cyc>=spi_done){spi_active=0;spif=1;m[0x4D]|=0x80;tbyte(spi_b);} else if(spi_done<nextev)nextev=spi_done; }
  if(twi_op){ if(cyc>=twi_at){ int o=twi_op;twi_op=0; if(o==1){m[0xB9]=(m[0xB9]&3)|(tw_state?0x10:0x08);tw_state=1;ophase=0;m[0xBC]|=0x80;} else if(o==2){m[0xBC]&=~0x10;tw_state=0;ophase=0;} else { int first=ophase==0; obyte(m[0xBB]); u8 s=first?(sel?0x18:0x20):(sel?0x28:0x30); m[0xB9]=(m[0xB9]&3)|s; m[0xBC]|=0x80;} } else if(twi_at<nextev)nextev=twi_at; }
}
static u8 rd(u16 a){ if(a>RAMEND){st_badaddr++;return 0;} switch(a){
  case 0x29:{ return pind_in; }
  case 0x23: return m[0x25]&m[0x24]; case 0x26: return 0xFF;
  case 0x46: t0sync(); return m[0x46]; case 0x35: t0sync(); return m[0x35];
  case 0x4D: if(spi_active&&cyc>=spi_done)events(); if(m[0x4D]&0x80)spi_read=1; return m[0x4D];
  case 0x4E: if(spi_read){m[0x4D]&=0x7F;spi_read=0;spif=0;} return 0xFF;
  case 0xC6:{ u8 v=fifo[0]; if(fifon){fifo[0]=fifo[1];fifon--;} if(!fifon)m[0xC0]&=~0x80; return v;}
  case 0x5F: return sr; }
  return m[a]; }
static void wr(u16 a,u8 v){ if(a>RAMEND){st_badaddr++;return;} switch(a){
  case 0x23: m[0x25]^=v;return; case 0x26: m[0x28]^=v;return; case 0x29: m[0x2B]^=v;return;
  case 0x35: m[0x35]&=~v;return; case 0x3B: m[0x3B]&=~v;return;
  case 0x3E: marks[nmarks&65535]=cyc;markv[nmarks&65535]=v;nmarks++;m[a]=v;return;
  case 0x45: case 0x46: t0sync();m[a]=v;t0base=cyc;nextev=cyc;return;
  case 0x4D: m[0x4D]=(m[0x4D]&0xC0)|(v&1);return;
  case 0x4E:{ if(spi_read){m[0x4D]&=0x7F;spi_read=0;} if(spi_active&&cyc>=spi_done)events(); if(spi_active){st_wcol++;m[0x4D]|=0x40;return;} m[0x4D]&=0x7F; static const int d[4]={4,16,64,128}; int k=d[m[0x4C]&3]; if(m[0x4D]&1)k/=2; spi_b=v;spi_active=1;spi_done=cyc+8*k+(k==2);if(spi_done<nextev)nextev=spi_done;return;}
  case 0x5F: sr=v;nextev=cyc;return;
  case 0xC0: m[0xC0]=(m[0xC0]&~(v&0x40)&0xFC)|(v&3);return;
  case 0xC1: m[a]=v;nextev=cyc;return;
  case 0xC6: if(!(m[0xC1]&8))return; if(!tx_shift){tx_sh=v;tx_shift=1;tx_done=cyc+bitcyc()*10;if(tx_done<nextev)nextev=tx_done;}else{tx_hd=v;tx_hold=1;m[0xC0]&=~0x20;}return;
  case 0x3F: { u16 ea=(m[0x42]<<8|m[0x41])&1023; if(v&1)m[0x40]=eep[ea]; if((v&2)){eep[ea]=m[0x40];} m[a]=v&~7; return; }
  case 0xBC:{ u8 keep=m[0xBC]; m[0xBC]=v&~0x80; if(!(v&0x80)){m[0xBC]|=keep&0x80;return;} if(!(v&4))return; if(v&0x20){twi_op=1;twi_at=cyc+scl();} else if(v&0x10){twi_op=2;twi_at=cyc+scl();} else if(tw_state){twi_op=3;twi_at=cyc+9*scl();} if(twi_op&&twi_at<nextev)nextev=twi_at; return;}
  }
  m[a]=v; if(a==0x5D||a==0x5E){} }
static inline void push(u8 v){ m[SPw]=v; SPw--; if(SPw<minsp)minsp=SPw; }
static inline u8 pop(void){ SPw++; return SPw<=RAMEND?m[SPw]:0; }
#define B(x,n) (((x)>>(n))&1)
static inline void fset(int b,int v){ if(v)sr|=1<<b; else sr&=~(1<<b);} 
static inline void nz(u8 r){ fset(N,r>>7); fset(Z,r==0); fset(S,B(sr,N)^B(sr,V)); }
static u8 add(u8 a,u8 b,int c){ u8 r=a+b+c; u8 k=(a&b)|(b&~r)|(~r&a); fset(H,B(k,3));fset(C,B(k,7));fset(V,B((a&b&~r)|(~a&~b&r),7));nz(r);return r;}
static u8 sub(u8 a,u8 b,int c,int kz){ u8 r=a-b-c; u8 k=(~a&b)|(b&r)|(r&~a); int oz=B(sr,Z); fset(H,B(k,3));fset(C,B(k,7));fset(V,B((a&~b&~r)|(~a&b&r),7));nz(r); if(kz)fset(Z,(r==0)&&oz); return r;}
static u8 lg(u8 r){fset(V,0);nz(r);return r;}
static int is32(u16 o){return (o&0xFE0E)==0x940C||(o&0xFE0E)==0x940E||(o&0xFC0F)==0x9000;}
static void skip(void){ int w=is32(fl[pc&0x3FFF])?2:1; pc+=w; cyc+=w; }
static int inh; static void irq(int v,int clr){ push(pc&0xFF);push(pc>>8); sr&=~0x80; pc=v*2; cyc+=4; }
static int doirq(void){ if(!(sr&0x80))return 0;
  if(m[0x3B]&4&&m[0x68]&4){m[0x3B]&=~4;irq(5,0);return 1;}
  if((m[0x6E]&2)&&(m[0x35]&2)){m[0x35]&=~2;irq(14,0);return 1;}
  if((m[0x6E]&1)&&(m[0x35]&1)){m[0x35]&=~1;irq(16,0);return 1;}
  if((m[0xC1]&0x80)&&(m[0xC0]&0x80)){irq(18,0);return 1;}
  if((m[0xC1]&0x20)&&(m[0xC0]&0x20)){irq(19,0);return 1;}
  if((m[0xBC]&1)&&(m[0xBC]&0x80)){irq(24,0);return 1;}
  return 0; }
#define RW(n) (*(u16*)&m[n])
void sim_run(u64 until){
 while(cyc<until){
  if(cyc>=nextev)events();
  if(inh)inh=0; else if(sr&0x80) doirq();
  u16 o=fl[pc&0x3FFF]; pc++; cyc++;
  int d=(o>>4)&31, r=(o&15)|((o>>5)&16); int dh=16+((o>>4)&15); u8 K=((o>>4)&0xF0)|(o&15);
  switch(o>>12){
  case 0: if(o==0)break; if((o&0xFF00)==0x0100){RW((d&15)*2)=RW((o&15)*2);break;}
    if((o&0xFF00)==0x0200){ int p=(int8_t)m[dh]*(int8_t)m[16+(o&15)];RW(0)=p;fset(C,(p>>15)&1);fset(Z,(u16)p==0);cyc++;break;}
    if((o&0xFF00)==0x0300){ int a=16+((o>>4)&7),b=16+(o&7); int p; int sel2=((o>>6)&2)|((o>>3)&1); if(sel2==0||sel2==1){} if(sel2==0)p=(int8_t)m[a]*m[b]; else if(sel2==1)p=m[a]*m[b]; else if(sel2==2)p=(int8_t)m[a]*(int8_t)m[b]; else p=(int8_t)m[a]*m[b]; fset(C,(p>>15)&1); if(sel2)p<<=1; RW(0)=p;fset(Z,(u16)p==0);cyc++;break;}
    if((o&0xFC00)==0x0400){sub(m[d],m[r],B(sr,C),1);break;} if((o&0xFC00)==0x0800){m[d]=sub(m[d],m[r],B(sr,C),1);break;} m[d]=add(m[d],m[r],0);break;
  case 1: if((o&0xFC00)==0x1000){if(m[d]==m[r])skip();}else if((o&0xFC00)==0x1400)sub(m[d],m[r],0,0);else if((o&0xFC00)==0x1800)m[d]=sub(m[d],m[r],0,0);else m[d]=add(m[d],m[r],B(sr,C));break;
  case 2: if((o&0xFC00)==0x2000)m[d]=lg(m[d]&m[r]);else if((o&0xFC00)==0x2400)m[d]=lg(m[d]^m[r]);else if((o&0xFC00)==0x2800)m[d]=lg(m[d]|m[r]);else m[d]=m[r];break;
  case 3: sub(m[dh],K,0,0);break; case 4:m[dh]=sub(m[dh],K,B(sr,C),1);break;case 5:m[dh]=sub(m[dh],K,0,0);break;case 6:m[dh]=lg(m[dh]|K);break;case 7:m[dh]=lg(m[dh]&K);break;
  case 8: case 10: { int q=(o&7)|((o>>7)&0x18)|((o>>8)&0x20); u16 a=((o&8)?RW(28):RW(30))+q; cyc++; if(o&0x200)wr(a,m[d]);else m[d]=rd(a);break;}
  case 9: {
    if((o&0xFC00)==0x9000){ int op4=o&15; cyc++; int st=(o>>9)&1; 
      if(op4==0){ u16 a=fl[pc&0x3FFF];pc++; if(st)wr(a,m[d]);else m[d]=rd(a);break;}
      if(op4==15){ if(st)push(m[d]);else m[d]=pop();break;}
      if(!st&&(op4==4||op4==5)){ u16 z=RW(30); m[d]=((u8*)fl)[z&0x7FFF]; if(op4==5)RW(30)=z+1; cyc++;break;}
      int pr=(op4>=12)?26:(op4>=8)?28:30; u16 a=RW(pr); int md=op4&3; if(md==2)a--; 
      if(st)wr(a,m[d]);else{u8 v=rd(a);m[d]=v;} if(md==1)RW(pr)=a+1; else if(md==2)RW(pr)=a; break;}
    if((o&0xFE00)==0x9400){ int op4=o&15; u8 x=m[d];
      switch(op4){
       case 0:m[d]=~x;fset(C,1);lg(m[d]);fset(C,1);break; case 1:{u8 q=-x;fset(H,B(q|x,3));fset(V,q==0x80);fset(C,q!=0);nz(q);m[d]=q;break;}
       case 2:m[d]=x<<4|x>>4;break; case 3:m[d]=x+1;fset(V,x==0x7F);nz(m[d]);break; case 10:m[d]=x-1;fset(V,x==0x80);nz(m[d]);break;
       case 5:{u8 q=(x>>1)|(x&0x80);fset(C,x&1);fset(N,q>>7);fset(V,B(sr,N)^(x&1));nz(q);m[d]=q;break;}
       case 6:{u8 q=x>>1;fset(C,x&1);fset(V,x&1);nz(q);m[d]=q;break;}
       case 7:{u8 q=(x>>1)|(B(sr,C)<<7);fset(C,x&1);fset(V,(q>>7)^(x&1));nz(q);m[d]=q;break;}
       case 8: if((o&0xFF8F)==0x9408){sr|=1<<((o>>4)&7);if(((o>>4)&7)==7)inh=1;break;} if((o&0xFF8F)==0x9488){sr&=~(1<<((o>>4)&7));break;}
         if(o==0x9508||o==0x9518){u16 h=pop();u16 l=pop();pc=h<<8|l;cyc+=3;if(o==0x9518)sr|=0x80;break;} if(o==0x9588||o==0x95A8||o==0x9598)break;
         if(o==0x95C8){m[0]=((u8*)fl)[RW(30)&0x7FFF];cyc+=2;break;} st_badop++;st_badpc=pc-1;break;
       case 9: if(o==0x9409){pc=RW(30);cyc++;}else if(o==0x9509){push(pc&0xFF);push(pc>>8);pc=RW(30);cyc+=2;}else{st_badop++;st_badpc=pc-1;}break;
       case 12:case 13:pc=fl[pc&0x3FFF];cyc+=2;break; case 14:case 15:{u16 t=fl[pc&0x3FFF];pc++;push(pc&0xFF);push(pc>>8);pc=t;cyc+=3;break;}
       default:st_badop++;st_badpc=pc-1;} break;}
    if((o&0xFE00)==0x9600){ int p=24+((o>>4)&3)*2; int k=(o&15)|((o>>2)&0x30); u16 a=RW(p),q; if(o&0x100){q=a-k;fset(V,((a&~q)>>15)&1);fset(C,((q&~a)>>15)&1);}else{q=a+k;fset(V,((~a&q)>>15)&1);fset(C,((~q&a)>>15)&1);} RW(p)=q;fset(N,q>>15);fset(Z,q==0);fset(S,B(sr,N)^B(sr,V));cyc++;break;}
    if((o&0xFC00)==0x9800){ int a=0x20+((o>>3)&31),b=o&7; int k=(o>>8)&3; if(k==0||k==2){ if(a==0x23||a==0x26||a==0x29||a==0x35){if(k==2)wr(a,1<<b);} else {u8 v=m[a]; wr(a,k==2?v|(1<<b):v&~(1<<b));} cyc++;} else { int v=B(rd(a),b); if(v==(k==3))skip(); } break;}
    { u16 p=m[d]*m[r]; RW(0)=p; fset(C,p>>15); fset(Z,p==0); cyc++; } break; }
  case 11:{ int a=0x20+((o&15)|((o>>5)&0x30)); if(o&0x800)wr(a,m[d]);else m[d]=rd(a); if((o&0x800)&&(a==0x5D||a==0x5E))if(SPw<minsp&&a==0x5D)minsp=SPw; break;}
  case 12:{ int k=o&0xFFF; if(k&0x800)k-=0x1000; pc=(pc+k)&0x3FFF; cyc++; break;}
  case 13:{ int k=o&0xFFF; if(k&0x800)k-=0x1000; push(pc&0xFF);push(pc>>8); pc=(pc+k)&0x3FFF; cyc+=2; break;}
  case 14: m[dh]=K;break;
  case 15:{ int k=(o>>3)&127; if(k&64)k-=128; int b=o&7; switch((o>>9)&7){
     case 0:case 1:if(B(sr,b)){pc+=k;cyc++;}break; case 2:case 3:if(!B(sr,b)){pc+=k;cyc++;}break;
     case 4: m[d]=(m[d]&~(1<<b))|(B(sr,T)<<b);break; case 5: fset(T,B(m[d],b));break;
     case 6: if(!B(m[d],b))skip();break; case 7: if(B(m[d],b))skip();break; } break;}
  }
 }
}
