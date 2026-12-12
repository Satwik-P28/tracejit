#include <unistd.h>
#include <fcntl.h>
#include <errno.h>
int main(void){
  int fd = open("out.txt", O_CREAT|O_EXCL|O_WRONLY, 0600);
  if(fd < 0){
    const char *m = (errno==EEXIST) ? "exists\n" : "error\n";
    (void)!write(1, m, (errno==EEXIST)?7:6);
    return 1;
  }
  if(write(fd,"RRRRRRRRRRRRRRRR",16)!=16) return 3;
  close(fd);
  (void)!write(1,"ok\n",3);
  return 0;
}
