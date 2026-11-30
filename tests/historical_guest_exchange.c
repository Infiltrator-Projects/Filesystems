/* Test-only: real guest exchange against released Common V2 modules.
 * Never accepts block devices or installs a filesystem on the host. */
#include "independent_image_io.h"
#include <infiltratr/filesystem_module_v2.h>
#include <stdlib.h>
#include <string.h>
#include <dlfcn.h>
#define N 45056u
static void *allocate(void *ctx,size_t n){(void)ctx;return malloc(n);}
static void release(void *ctx,void *p){(void)ctx;free(p);}
static void log_msg(void *ctx,uint32_t severity,const char *msg){
 (void)ctx;fprintf(stderr,"provider[%u]: %s\n",severity,msg);
}
#define REQUIRE(c) do {if(!(c)){fprintf(stderr,"failed line %d: %s\n",__LINE__,#c);return 1;}}while(0)
#define OK(c) do {int rc=(c);if(rc!=IFS_FS_OK){fprintf(stderr,"line %d: %s -> %d\n",__LINE__,#c,rc);return 1;}}while(0)
int main(int argc,char **argv){
 REQUIRE(argc==7);
 int prepare=!strcmp(argv[1],"prepare");
 REQUIRE(prepare||!strcmp(argv[1],"verify"));
 const char *id=argv[3];uint32_t variant=(uint32_t)strtoul(argv[4],NULL,10);
 uint32_t options[2]={1,(uint32_t)strtoul(argv[5],NULL,10)};
 int cpm=!strcmp(id,"cpm");
 const char *diskdef="diskdef exchange\nseclen 128\ntracks 255\nsectrk 128\nblocksize 2048\nmaxdir 1024\nskew 0\nboottrk 0\nos 2.2\nend\n";
 const char *original=cpm?"/00/HOST.BIN":"/HOST.BIN";
 const char *copied=cpm?"/00/GUEST.BIN":"/GUEST.BIN";
 TestDisk d;REQUIRE(disk_open(&d,argv[6])==0);
 void *lib=dlopen(argv[2],RTLD_NOW|RTLD_LOCAL);
 if(!lib){fprintf(stderr,"%s\n",dlerror());return 1;}
 IfsFsModuleApiEntryV2 entry=(IfsFsModuleApiEntryV2)dlsym(lib,IFS_FS_COMMON_EXPORT_V2);
 REQUIRE(entry);const IfsFsModuleApiV2 *api=entry();
 REQUIRE(ifs_fs_api_v2_valid(api,id));
 const IfsFsCoreOpsV2 *core=(const void *)ifs_fs_group_v2(api,IFS_FS_GROUP_CORE);
 const IfsFsVolumeOpsV2 *vol=(const void *)ifs_fs_group_v2(api,IFS_FS_GROUP_VOLUME);
 REQUIRE(core&&vol&&core->create&&core->write&&core->stat&&core->read&&vol->format&&vol->check);
 IfsFsHostRuntimeV2 h={.abi_version=2,.structure_bytes=sizeof h,
 .capabilities=IFS_FS_HOST_EXCLUSIVE|IFS_FS_HOST_DURABLE|IFS_FS_HOST_LOG,
 .volume_bytes=d.bytes,.logical_sector_bytes=512,.physical_sector_bytes=512,
 .maximum_transfer_bytes=4096,.context=&d,.read_at=disk_read,.write_at=disk_write,
 .flush=disk_flush,.allocate=allocate,.release=release,.log=log_msg};
 if(!strncmp(id,"minix",5)){h.options_format_id=id;h.options_data=options;h.options_bytes=sizeof options;}
 if(cpm){h.options_format_id=id;h.options_data=diskdef;h.options_bytes=(uint32_t)strlen(diskdef);}
 unsigned char expected[N],got[N];
 for(unsigned i=0;i<N;i++)expected[i]=(unsigned char)((i*73u+(i>>7)*19u)^0xa5u);
 REQUIRE(ifs_fs_host_v2_valid(&h));
 if(prepare)OK(vol->format(&h,variant,NULL,0));
 void *m=NULL;IfsFsVolumeInfoV2 info={.structure_bytes=sizeof info};OK(core->mount(&h,&m,&info));
 char name[256];IfsFsEntryV2 e={.structure_bytes=sizeof e,.name=name,.name_capacity=sizeof name};
 if(prepare){
   OK(core->create(m,original,1));OK(core->write(m,original,0,expected,N));
   REQUIRE(core->stat(m,copied,&e)!=IFS_FS_OK);
 }else{
   OK(core->stat(m,copied,&e));REQUIRE(e.size_bytes==N);
   OK(core->read(m,copied,0,got,N));REQUIRE(!memcmp(got,expected,N));
 }
 OK(core->stat(m,original,&e));REQUIRE(e.size_bytes==N);
 OK(core->read(m,original,0,got,N));REQUIRE(!memcmp(got,expected,N));
 uint64_t errors=UINT64_MAX;OK(vol->check(m,0,&errors));REQUIRE(errors==0);
 OK(core->unmount(m));REQUIRE(disk_flush(&d)==0);close(d.fd);dlclose(lib);
 printf("%s %s: %u bytes, native integrity verified\n",id,argv[1],N);return 0;
}
