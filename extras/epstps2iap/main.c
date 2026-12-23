
/*
 * Modified copy of https://github.com/jinglewu/epstps2iap (commit 81bf1c3),
 * Apache License 2.0, see LICENSE.  Changes are marked "fixit:" and listed in
 * README.md.
 */
#include "main.h"

static int device_fd=-1;
static int dev_serio_id=1;
static int print_message=0;
static int print_progress=0;
static int extended_ps2_exercise;

static int m_LittleEndia = 1;
static int support_warpMode;
static int into_wrap_data;
static int poll_time_out = POLL_TIMEOUT;
static FLASH_HANDLER   m_FlashHandle;
static int file_fd;
static int page_size=64;

static char *firmware_binaryB = "firmware/rankB-0x12.bin";	/* firmware blob */
static int serio_num=-1;
static int transparent_mode;	/* fixit: touchpad passes bytes to the stick */
static int in_bootloader;	/* fixit: the stick runs its bootloader */
static int allow_bootloader;	/* fixit: only flashing can deal with that */
static int iap_wait_ms;		/* fixit: see flash_rom() */
static int writing_started;	/* fixit: */
static int get_status(unsigned short *ctrl);
static int leave_transparent_mode();
static int wait_response_AA00(int ResponseTime);
/* Command line parsing related */
static char *progname;
static char *short_opts = ":b:s:gdmpuPzCRLt";
static const struct option long_opts[] = {
    /* name    hasarg *flag val */
{"rank_B",      1,   NULL, 'b'},
{"update",      0,   NULL, 'u'},
{"serionum",   1,   NULL, 's'},
{"get_current_version",    0,   NULL, 'g'},
{"get_module_id",    0,   NULL, 'm'},
{"help",     0,   NULL, '?'},
{"message",    0,   NULL, 'p'},
{"progress",    0,   NULL, 'P'},
{"version",    0,   NULL, 'z'},
{"debug",    0,   NULL, 'd'},
{"create_serio_node",    0,   NULL, 'C'},
{"remove_serio_node",    0,   NULL, 'R'},
{"leave_transparent",    0,   NULL, 'L'},	/* fixit: */
{"test_reset",    0,   NULL, 't'},	/* fixit: */
{NULL,       0,   NULL, 0},
};

static void usage(int errs)
{
    printf("\nUsage: %s [options]\n"
           "\n"
           "Firmware updater for elan standalone trackpoint V%s\n"
           "\n"
           "Options:\n"
           "\n"
           "  -b,--rank_B STR          	Firmware binary (default %s)\n"
           "  -s,--serionum INT      	/sys/bus/serio/devices/serioX\n"
           "  -g,--get_current_version      Get Firmware Version\n"
           "  -m,--get_module_id  		Get Module ID\n"
           "  -u,--update      		Update Firmware (rank B only); use tpfw, not this\n"
	   "  -L,--leave_transparent     	Take the touchpad out of transparent mode\n"
	   "  -t,--test_reset     		Reset the stick, then get Firmware Version\n"
	   "  -C,--create_serio_node     	Create Serio Driver\n"
	   "  -R,--remove_serio_node      	Reomove Serio Driver\n"
           "  -p,--message            	Print Message\n"
           "  -P,--progress           	Print Progress\n"
	   "  -z,--version              	Version\n"
           "  -d,--debug               	Debug ps2 Message\n"
           "  -?,--help               	Show this message\n"
           "\n", progname, VERSION, firmware_binaryB);

    printf("Example:\n"
	   "Create Serio Driver  : ./epstps2_updater -C\n"
           "Update firmware      : ./epstps2_updater -a rankA.bin -b rankB.bin -c rankC.bin -u\n"
           "Get Firmware Version : ./epstps2_updater -g\n"
           "Get Module ID        : ./epstps2_updater -m\n"
	   "Remove Serio Driver  : ./epstps2_updater -R\n");

    exit(!!errs);
}

static int parse_cmdline(int argc, char *argv[])
{
    char *e = 0;
    int i, errorcnt = 0;
    int state = -1;
    progname = strrchr(argv[0], '/');
    if (progname)
        progname++;
    else
        progname = argv[0];

    opterr = 0;				/* quiet, you */
    while ((i = getopt_long(argc, argv, short_opts, long_opts, 0)) != -1) {
        switch (i) {
        case 'b':
            firmware_binaryB = optarg;
            break;
        case 's':
            serio_num = (uint16_t) strtoul(optarg, &e, 16);
            if (!*optarg || (e && *e)) {
                printf("Invalid argument: \"%s\"\n", optarg);
                errorcnt++;
            }
            break;

        case 'g':
            state = GET_FWVER_STATE;
            break;
        case 'm':
            state = GET_MODULEID_STATE;
            break;
        case 'u':
            state = IAP_STATE;
            break;
	case 'C':
            state = CREATE_SERIO_STATE;
            break;
	case 'R':
            state = REMOVE_SERIO_STATE;
            break;
	case 't':			/* fixit: */
            state = TEST_RESET_STATE;
            break;
	case 'L':			/* fixit: */
            state = LEAVE_TRANSPARENT_STATE;
            break;
        case 'p':
            print_message = 1;
            break;
        case 'P':
            print_progress = 1;
            break;
	case 'z':			
	    state = GET_SWVER_STATE;
	    break;
        case 'd':
            extended_ps2_exercise = 1;
            break;
        case '?':
            if (optopt)
                printf("Unrecognized option: -%c\n", optopt);
            else
                printf("Unrecognized option: %s\n",
                       argv[optind - 1]);
            errorcnt++;
            break;
        case ':':
            printf("Missing argument to %s\n", argv[optind - 1]);
            errorcnt++;
            break;
        default:
            printf("Internal error at %s:%d\n", __FILE__, __LINE__);
            exit(1);
        }
    }

    if (errorcnt)
        usage(errorcnt);
    return state;

}
static void output_message(const char *text)
{
    if(print_message){
        printf("%s\n", text);
    }
}
static int create_serioraw_node()
{

    DIR* FD;
    struct dirent* in_file;
    char pch[256];
    int count=-1;
    int start_num=0;
    int end_num=9;
    FILE  *entry_file;
    if (NULL == (FD = opendir (PSMOUSE_DRIVER_PATH)))  {
        if(print_message)
            printf("Create_SerioRaw_Node : Open %s Error \n",PSMOUSE_DRIVER_PATH);
        return DRIVER_CANNOT_OPENDIR;
    }
    while ((in_file = readdir(FD)))
    {
        if(strstr(in_file->d_name, "serio") == NULL) {
            continue;
        }
        char buffer[2];
        if(serio_num!=-1)
        {
            start_num=serio_num;
            end_num=serio_num+1;
        }
        for(int i=start_num; i<end_num ; i++)
        {
            sprintf(buffer,"%d",i);
            if(strstr(in_file->d_name, buffer ) == NULL) {
                continue;
            }
            //START Issue: Can't find driver node in first time  V1.2 JINGLE_WU 2017/08/24

            char pch[256];
            char str [80];
            sprintf(pch,"%sserio%d/description",PSMOUSE_DRIVER_PATH,i);
            entry_file = fopen(pch, "r");
            // fscanf (entry_file, "%s", str);
            fgets(str, sizeof(str), entry_file) ;

            if(print_message)
                printf("serach node1 : %s  description = %s %s\n", in_file->d_name, str,strstr (str,"i8042") );

            //printf("%s \n", str);
            if((strstr (str,"i8042") != NULL) && (strstr (str,"AUX") != NULL))
            {
                count=i;

                //printf("match count %d \n", i);
                goto create_node;
            }
            fclose(entry_file);

            //END Issue: Can't find driver node in first time  V1.2 JINGLE_WU 2017/08/24
        }

        if(print_message)
            printf("serach node1 : %s  \n", in_file->d_name);

    }

    if(count == -1)
        return DRIVER_NOT_FOUND;

create_node:

    sprintf(pch,"%sserio%d/drvctl",PSMOUSE_DRIVER_PATH,count);

    if( access( pch, F_OK ) == -1 ) {
        return DRVCTL_NOT_FOUND;
    }

    int ret =chmod(pch, S_IRWXU | S_IRWXG | S_IRWXO);

    if(ret < 0)
        return DRVCTL_CANNOT_ACCESS;

    entry_file = fopen(pch, "w");

    if (entry_file == NULL) {
        output_message("Create_SerioRaw_Node : DRIVER_CANNOT_WRITE \n");
        return DRVCTL_CANNOT_WRITE;
    }
    dev_serio_id = count;
    if(fprintf(entry_file, "serio_raw")<0)
    {
        output_message("Create_SerioRaw_Node : serio_raw not found..\n");
        fclose(entry_file);
        return NO_SERIO_RAW_DRIVER;
    }

    fclose(entry_file);

    return 1;
}

static int remove_serioraw_node()
{
    DIR* FD;
    FILE    *entry_file;
    if (NULL == (FD = opendir (PSMOUSE_DRIVER_PATH)))  {
        if(print_message)
            printf("Remove_SerioRaw_Node : Open %s Error \n",PSMOUSE_DRIVER_PATH);
        return DRIVER_CANNOT_OPENDIR;
    }
    char pch[256];
    sprintf(pch,"%sserio%d/drvctl",PSMOUSE_DRIVER_PATH,dev_serio_id);
    if(print_message)
        printf("Remove_SerioRaw_Node : %s \n", pch);
    if( access( pch, F_OK ) == -1 ) {
        return DRVCTL_NOT_FOUND;
    }

    int ret =chmod(pch, S_IRWXU | S_IRWXG | S_IRWXO);

    if(ret < 0)
    {
        //printf("Remove_SerioRaw_Node : DRVCTL_CANNOT_ACCESS \n");
        return DRVCTL_CANNOT_ACCESS;
    }

    entry_file = fopen(pch, "w");

    if (entry_file == NULL) {
        //printf("Remove_SerioRaw_Node : DRVCTL_CANNOT_WRITE \n");
        return DRVCTL_CANNOT_WRITE;
    }

    if(fprintf(entry_file, "rescan")<0)
    {
        output_message("Remove_SerioRaw_Node : error write rescan\n");
        fclose(entry_file);
        return DRVCTL_CANNOT_WRITE;
    }
    //printf("Remove_SerioRaw_Node : RESCAN \n");
    fclose(entry_file);

    return 1;
}
static int refresh_data()
{

    struct pollfd pfd;
    short revents;
    unsigned char readdata;

    pfd.fd = device_fd;
    pfd.events = POLLIN | POLLOUT;
    int counter=0;


    while (1) {

        int err = poll(&pfd, 1, poll_time_out);
        if (err == -1) {

            if(extended_ps2_exercise)
                printf("poll error \n");
            return READ_WAIT_POLL_ERR;
        }
        else if (err == 0)
        {
            if(extended_ps2_exercise)
                printf("poll timeout \n");
            poll_time_out = POLL_TIMEOUT_RETRY;
            return READ_WAIT_POLL_TIMEOUT;
        }
        revents = pfd.revents;
        if (revents & POLLIN) {
            //usleep(5*1000);
            if(!read(pfd.fd, &readdata, 1))
                return READ_NO_RESPONSE;

        }
        else if(revents & POLLOUT)
        {
            return RETURN_OK;
        }
        counter++;
        if(counter>=128)
            return RETURN_FAIL;

    }
    return RETURN_OK;
}
static int open_driver_node()
{

    int return_code=0;
    /*return_code = create_serioraw_node();
    if(return_code <= 0)
        return return_code;*/

    return_code = SERIORAW_NOT_CREATED;

    for(int i=0 ;i<100; i++)
    {
        char pch[256];
        sprintf(pch,"%s%d",SERIO_RAW_PATH, i);
        if( access( pch, F_OK ) == -1 ) {
            continue;
        }
        /*int ret = chmod(pch, S_IRWXU | S_IRWXG | S_IRWXO);
        if(ret < 0)
            return_code =  SERIORAW_CANNOT_ACCESS;*/

        if( access( pch, R_OK ) == -1 ) {
            return_code =  SERIORAW_CANNOT_READ;
        } else if( access( pch, W_OK ) == -1 ) {
            return_code =  SERIORAW_CANNOT_WRITE;
        }

        device_fd = open(pch, O_RDWR | O_NONBLOCK );
        if (device_fd == -1) {
            return_code = SERIORAW_CANNOT_OPEN;
	    return return_code;
        }
	else
        	refresh_data();
        if(print_message)
            printf("device_fd = %d\n",device_fd);
        return SERIORAW_RW_OK;
    }
    return return_code;
}


static int open_device()
{
    int result;
    output_message("Check Driver Node ...");
    result = open_driver_node();
    m_FlashHandle.ERROR_CODE = result;
    if (result == DRIVER_NOT_FOUND) {
        output_message("Serio Driver Node not found !");
        return -1;
    } else if (result == DRIVER_CANNOT_OPENDIR) {
        output_message("Permission Denied : Serio Driver Node Can't Open / Not Exits !");
        return -1;

    } else if (result == SERIORAW_CANNOT_ACCESS) {
        output_message("Permission Denied : Root Privilege is Needed!");
        return -1;

    } else if (result == SERIORAW_CANNOT_READ) {
        output_message("Permission Denied : Serio Raw Driver Node Can't Access (READ) !");
        return -1;

    } else if (result == SERIORAW_CANNOT_WRITE) {
        output_message("Permission Denied : Serio Raw Driver Node Can't Access (WRITE) !");
        return -1;
    } else if (result == SERIORAW_CANNOT_OPEN) {
        output_message("Permission Denied : Serio Raw Driver Node Failed !");
        return -1;

    } else if (result == DRVCTL_CANNOT_ACCESS) {
        output_message("Permission Denied : Root Privilege is Needed!");
        return -1;

    } else if (result == DRVCTL_NOT_FOUND) {
        output_message("Permission Denied : Serio Driver drvctl Node Not found !");
        return -1;

    } else if (result == DRVCTL_CANNOT_WRITE) {
        output_message("Permission Denied : Serio Driver drvctl Node Can't Access (WRITE) !");
        return -1;
    } else if (result == NO_SERIO_RAW_DRIVER) {
        output_message("Permission Denied : Serio Raw Driver not found !");
        return -1;
    }
    else if (result == SERIORAW_NOT_CREATED) {
        output_message("Permission Denied : Serio Driver has not created a Serio Raw Node !");
        return -1;
    }
    return 0;
}
static int close_device()
{

    if (device_fd==-1)
	return -1;

    leave_transparent_mode();	/* fixit: */
    close(device_fd);

    /*int result;
    output_message("Remove Driver Node ...");
    result = remove_serioraw_node();
    m_FlashHandle.ERROR_CODE = result;
    if (result == DRIVER_NOT_FOUND) {
        output_message("Driver Node not found !");
        return -1;
    } else if (result == DRIVER_CANNOT_OPENDIR) {
        output_message("Permission Denied : Driver Node Can't Open / Not Exits !");
        return -1;
    } else if (result == DRVCTL_CANNOT_ACCESS) {
        output_message("Permission Denied : Root Privilege is Needed!");
        return -1;

    } else if (result == DRVCTL_NOT_FOUND) {
        output_message("Permission Denied : Serio Driver drvctl Node Not found !");
        return -1;

    } else if (result == DRVCTL_CANNOT_WRITE) {
        output_message("Permission Denied : Serio Driver drvctl Node Can't Access (WRITE) !");
        return -1;
    }*/
    return 0;

}

static int remove_serio()
{
    int result;
    output_message("Remove Driver Node ...");
    result = remove_serioraw_node();
    m_FlashHandle.ERROR_CODE = result;
    if (result == DRIVER_NOT_FOUND) {
        output_message("Driver Node not found !");
        return -1;
    } else if (result == DRIVER_CANNOT_OPENDIR) {
        output_message("Permission Denied : Driver Node Can't Open / Not Exits !");
        return -1;
    } else if (result == DRVCTL_CANNOT_ACCESS) {
        output_message("Permission Denied : Root Privilege is Needed!");
        return -1;

    } else if (result == DRVCTL_NOT_FOUND) {
        output_message("Permission Denied : Serio Driver drvctl Node Not found !");
        return -1;

    } else if (result == DRVCTL_CANNOT_WRITE) {
        output_message("Permission Denied : Serio Driver drvctl Node Can't Access (WRITE) !");
        return -1;
    }
    return 0;

}

static int create_serio()
{
    int result=0;
    result = create_serioraw_node();
    if(result <= 0)
    {
	if (result == DRIVER_NOT_FOUND) {
        	output_message("Serio Driver Node not found !");
        	return -1;
    	} else if (result == DRIVER_CANNOT_OPENDIR) {
        	output_message("Permission Denied : Serio Driver Node Can't Open / Not Exits !");
        	return -1;

    	} else if (result == SERIORAW_CANNOT_ACCESS) {
        	output_message("Permission Denied : Root Privilege is Needed!");
        	return -1;

    	} else if (result == SERIORAW_CANNOT_READ) {
        	output_message("Permission Denied : Serio Raw Driver Node Can't Access (READ) !");
        	return -1;

    	} else if (result == SERIORAW_CANNOT_WRITE) {
        	output_message("Permission Denied : Serio Raw Driver Node Can't Access (WRITE) !");
        	return -1;
    	} else if (result == SERIORAW_CANNOT_OPEN) {
        	output_message("Permission Denied : Serio Raw Driver Node Failed !");
        	return -1;

    	} else if (result == DRVCTL_CANNOT_ACCESS) {
        	output_message("Permission Denied : Root Privilege is Needed!");
        	return -1;

    	} else if (result == DRVCTL_NOT_FOUND) {
        	output_message("Permission Denied : Serio Driver drvctl Node Not found !");
        	return -1;

    	} else if (result == DRVCTL_CANNOT_WRITE) {
        	output_message("Permission Denied : Serio Driver drvctl Node Can't Access (WRITE) !");
        	return -1;
    	} else if (result == NO_SERIO_RAW_DRIVER) {
        	output_message("Permission Denied : Serio Raw Driver not found !");
        	return -1;
    	}
    	else if (result == SERIORAW_NOT_CREATED) {
        	output_message("Permission Denied : Serio Driver has not created a Serio Raw Node !");
        	return -1;
    	}

   }
   
   return 0;
}
static int read_one_data(unsigned char *readdata)
{
    struct pollfd pfd;
    short revents;

    pfd.fd = device_fd;
    pfd.events = POLLIN | POLLPRI;
    int counter=0;

    while (1) {
        int err = poll(&pfd, 1, poll_time_out);
        if (err == -1) {
            if(extended_ps2_exercise)
                printf("read_one_data poll error\n");

            return READ_WAIT_POLL_ERR;
        }
        else if (err == 0)
        {
            if(extended_ps2_exercise)
                printf("read_one_data poll timeout \n");

            poll_time_out = POLL_TIMEOUT_RETRY;
            return READ_WAIT_POLL_TIMEOUT;
        }

        revents = pfd.revents;
        if (revents & POLLIN) {
            //usleep(response_time);
            if(!read(pfd.fd, readdata, 1))
            {
                if(extended_ps2_exercise)
                    printf("read_one_data no respones\n");
                return READ_NO_RESPONSE;
            }
            return READ_RET_OK;
        }
        counter++;
        if(counter>=5)
            return RETURN_FAIL;
    }
    return READ_RET_FAIL;
}

static int read_data(unsigned char* data, int count)
{

    if(device_fd==-1)
	 return -1;

    unsigned char readdata;
    for(int i=0; i<count; i++)
    {
        int ret = read_one_data(&readdata);
        if(ret<=0)
        {
            return ret;
        }
        data[i] = readdata;
    }
    return 1;

}
static int send_data(unsigned char* data, int count)
{
    unsigned char readdata;

    if(device_fd==-1)
	 return -1;

    for(int i = 0; i < count  ; i++)
    {
        if((data[i] >> 4) != 0x0)
            into_wrap_data=0;

	//printf("send_data 1\n");
        refresh_data();
	//printf("send_data 2\n");	
        if(!write (device_fd, &data[i], 1))
        {
            return WRITE_DATA_FAIL;
        }
	//printf("send_data 3\n");
        if(read_one_data(&readdata)<=0)
        {
            return WRITE_NO_RESPONSE;
        }

	//printf("send_data 4\n");
        if(into_wrap_data==1)
        {
            if(readdata != data[i]) {   //NO ECHO
                if(extended_ps2_exercise)
                    printf("write: WRAP MODE NO ECHO %x - %x\n", data[i],readdata);
                return WRITE_RET_NO_WRAP;
            }

        }
        else {
            if(readdata == 0xFE) //NAK
            {
                if(extended_ps2_exercise)
                    printf("write: %x - NAK %x\n", data[i],readdata);
                return WRITE_RET_NACK;
            }
            else if(readdata == 0xFC) //FC
            {
                if(extended_ps2_exercise)
                    printf("write: %x - FC %x\n", data[i],readdata);
                return WRITE_RET_ERR;
            }
            else if(readdata ==  data[i]) //In Wrap Mode
            {
                if(extended_ps2_exercise)
                    printf("write: %x - %x\n", data[i],readdata);
                unsigned char r = 0xEC;
                send_data(&r,1);
                return WRITE_RET_ERR;
            }
            else if(readdata != 0xFA) {  //NO ACK
                if(extended_ps2_exercise)
                    printf("write: %x - NO ACK %x\n", data[i],readdata);
                return WRITE_RET_NO_ACK;
            }
        }
        if(data[i] == 0xEE)
            into_wrap_data=1;
    }

    return WRITE_RET_OK;
}

static int ps2_rawctrl_command(unsigned char* cmd, int cmd_count, unsigned char* response, int res_count)
{

    int check = -1;
    
    if(device_fd==-1)
	 return -1;

    for(int i=0; i<3; i++)
    {
        if(send_data (cmd, cmd_count) > 0)
        {
            check=0;
            i=3;
        }
        else {
            usleep(30000);
            refresh_data();
        }
    }
    if(check==-1)
        return -1;

    if(res_count==0)
        return 0;

    if(read_data (response, res_count) <= 0)
        return -1;

    return res_count;

}
static int ps2_rawctrl_command_only(unsigned char* cmd, int cmd_count)
{
    int check = -1;

    if(device_fd==-1)
	 return -1;

    for(int i=0; i<3; i++)
    {
        if(send_data (cmd, cmd_count) > 0)
        {
            check=0;
            i=3;
        }
        else {
            usleep(30000);
            refresh_data();
        }
    }
    return check;
}

static int enable_pst ()
{
    int i=0;
    int  Status;
    for(i=0; i<3; i++)
    {
        unsigned char Commands[1] = {0xF4};
        Status =  ps2_rawctrl_command_only(Commands, (int)sizeof(Commands));
        if (Status<0)
        {
            if(print_message)
                printf("enable_pst FAIL Retry %d \n", i);
        }
        else
            return 0;
    }
    if(print_message)
        printf("enable_pst FAIL: Status %x \n", Status);
    m_FlashHandle.ERROR_CODE = ENABLE_PST_FAIL;
    return Status;
}

static int disable_pst ()
{
    int i=0;
    int  Status;
    for(i=0; i<3; i++)
    {
        unsigned char Commands[1] = {0xF5};
        Status =  ps2_rawctrl_command_only(Commands, (int)sizeof(Commands));
        if (Status<0)
        {
            if(print_message)
                printf("DisableKb FAI Retry %d \n", i);
        }
        else
            return 0;
    }
    if(print_message)
        printf("DisableKb FAIL: Status %x \n", Status);

    m_FlashHandle.ERROR_CODE = DISABLE_PST_FAIL;
    return Status;
}
static int read_special_id(unsigned char *res)
{
    unsigned char cmd[4] = { 0xE6, 0xE6, 0xE6, 0xE9 };
    return ps2_rawctrl_command(cmd, (int)sizeof(cmd), res, 3);
}
static int is_elan_pst()
{
    unsigned char res[3];

    output_message("is_elan_pst()\n");
    if(read_special_id(res)>=0)
    {
        if(print_message)
            printf("ReadSpecialID 0x%x 0x%x 0x%x\n", res[0],res[1],res[2]);
        /* fixit: Lenovo's updater also accepts 0x00 as the last byte */
        if((res[0]==0x3c)&&(res[1]==0x03)&&((res[2]==0x01)||(res[2]==0x00)))
        {
            //PstVendor = 0x03;  //Elan PST
            return 0x03;
        }

    }
    return -1;

}


/*
 * fixit: the stick sits behind a Synaptics touchpad.  In transparent mode the
 * touchpad passes every byte through.  Both sequences are the ones Lenovo's
 * updater (FWUpdate.exe 1.0.0.49) sends.
 */
static int enter_transparent_mode()
{
    unsigned char cmd[10] = {0xE8,0x03,0xE8,0x02,0xE8,0x00,0xE8,0x01,0xF3,0x14};

    unsigned short ctrl;

    output_message("enter_transparent_mode()\n");
    if(is_elan_pst()>0 || get_status(&ctrl)==0)
    {
        output_message("already in transparent mode\n");
        transparent_mode = 1;
        return 0;
    }
    if(ps2_rawctrl_command_only(cmd, (int)sizeof(cmd))<0)
        return -1;
    transparent_mode = 1;
    usleep(50*1000);
    return 0;
}
/*
 * E7 E7 E6 alone does not end it (seen on a TM3512).  Lenovo's updater follows
 * it with a plain FF: without E7 in front, that one is for the touchpad.
 */
static int leave_transparent_mode()
{
    unsigned char cmd[3] = {0xE7,0xE7,0xE6};
    unsigned char reset[1] = {0xFF};
    unsigned char res[3];
    int i;

    if(!transparent_mode)
        return 0;
    for(i=0; i<3; i++)
    {
        output_message("leave_transparent_mode()");
        ps2_rawctrl_command_only(cmd, (int)sizeof(cmd));
        if(ps2_rawctrl_command_only(reset, (int)sizeof(reset))==0)
            wait_response_AA00(3000);
        refresh_data();
        if(read_special_id(res)>=0 && !(res[0]==0x3c && res[1]==0x03)
           && res[0]!=0xFF)		/* FF: the stick's bootloader */
        {
            transparent_mode = 0;
            output_message("the touchpad answers again");
            return 0;
        }
    }
    output_message("the touchpad is STILL in transparent mode");
    return -1;
}

static int read_fw_version(unsigned char *ver)
{

    unsigned char Buffer[10] = { 0xE6,0xE8,0x00,0xE8,0x00,0xE8,0x00,0xE8,0x01,0xE9};
    unsigned char res[3];
    output_message("read_fw_version()\n");
    *ver=0xFF;
    if(ps2_rawctrl_command(Buffer, (int)sizeof(Buffer),res,3)>=0)
    {
        *ver = res[2];
    }
    else {
        m_FlashHandle.ERROR_CODE = READ_FW_VER_FAIL;
        return -1;
    }
    if(print_message)
        printf("Read FW Version 0x%x 0x%x ver: %x\n", res[0],res[1],res[2]);
    return 0;
}
static int read_module_id(unsigned char *SampleVersion,unsigned short *UniqueID)
{
    unsigned char Commands[10] =  {0xE6,0xE8,0x00,0xE8,0x00,0xE8,0x00,0xE8,0x03,0xE9};
    unsigned char res[3];
    output_message("read_module_id()\n");
    if(ps2_rawctrl_command(Commands, (int)sizeof(Commands),res,3)>=0)  {
        *SampleVersion = res[0];
        *UniqueID = res[1];
        if(*UniqueID==0x00)
            *UniqueID=0x0D;
        if(print_message)
            printf("ReadUniqueID SampleVersion 0x%x UniqueID 0x%x%x\n", res[0],res[1],res[2]);
    }
    else
    {
        output_message("ReadUniqueID FAIL\n");
        m_FlashHandle.ERROR_CODE = READ_MODULE_ID_FAIL;
        return -1;
    }

    return 0;
}
static int read_iap_version(unsigned char *IC_BODY_TYPE, unsigned char *INTERFACE_TYPE, unsigned char *IAP_VERSION)
{

    unsigned char Commands[10] = {0xE6,0xE8,0x00,0xE8,0x00,0xE8,0x01,0xE8,0x02,0xE9}; // D1 06
    unsigned char res[3];
    output_message("read_iap_version()\n");
    if(ps2_rawctrl_command(Commands, (int)sizeof(Commands),res,3)>=0) {
        *IC_BODY_TYPE = res[0];
        *INTERFACE_TYPE = res[1];
        *IAP_VERSION = res[2];
        if(print_message)
            printf("ReadIAPVersion : %d\n", *IC_BODY_TYPE);
    }
    else {
        output_message("ReadIAPVersion : FAIL\n");
        m_FlashHandle.ERROR_CODE = READ_IAP_VER_FAIL;
        return -1;
    }
    return 0;
}
static int load_bin_file(const char* fileName, unsigned long BootCodeStartAddr, unsigned short *app_prog_start)
{
    int m_FromFile;

    m_FromFile = open(fileName, O_RDONLY );
    if(m_FromFile==-1)
    {
        m_FlashHandle.ERROR_CODE = ERROR_OPEN_BIN;
        return -1;
    }

    int bin_size;
    unsigned char ReadTemp[12];
    unsigned int ReadCount = 0;
    bin_size  = lseek(m_FromFile, 0, SEEK_END);
    if (bin_size != 16384 && bin_size != 24576) // PST	// 1.0.0.14
    {
        m_FlashHandle.ERROR_CODE = ERROR_BIN_SIZE;
        return -1;
    }

    // Word Address
    lseek(m_FromFile, BootCodeStartAddr << 1, SEEK_SET);
    ReadCount = read (m_FromFile, ReadTemp, 12);
    if(ReadCount != 12)  {
        close (m_FromFile);
        m_FlashHandle.ERROR_CODE = ERROR_READ_BIN;
        return -1;
    }
    *app_prog_start = (unsigned short)(ReadTemp[7] << 8) | ReadTemp[6];
    file_fd = m_FromFile;
    //close (m_FromFile);
    return  bin_size;
}
static int set_wrap_mode()
{
    output_message("SetWrapMode\n");
    if(support_warpMode)
    {
        unsigned char Commands[1] = {0xEE};
        return ps2_rawctrl_command_only(Commands, (int)sizeof(Commands));
    }
    else
    {
        unsigned char Commands[1] = {0xF4};
        return ps2_rawctrl_command_only(Commands, (int)sizeof(Commands));

    }
}


static int reset_wrap_mode()
{
    output_message("ResetWrapMode\n");
    if(support_warpMode)
    {
        unsigned char Commands[1] = {0xEC};
        return ps2_rawctrl_command_only(Commands, (int)sizeof(Commands));
    }
    else
    {
        unsigned char Commands[1] = {0xF5};
        return ps2_rawctrl_command_only(Commands, (int)sizeof(Commands));

    }
}
static int send_word_data(unsigned int data, int mode)
{
    unsigned char send[40];

    if(mode==1)
    {
        if(extended_ps2_exercise)
            printf("SendWordData Wrap Mode Word data: 0x%.4X \n", data);

        int count=0;

        {
            for(int i = 12;i >= 0; i-=4)
            {
                send[count++] = (data >> i) & 0x000F;
                //printf("send[%d] = 0x%x\n", count-1, send[count-1]);
            }
        }

        if(ps2_rawctrl_command_only(send, count)==0)
            return 0;
    }
    else
    {
        int count=0;
        {
            //send[count++] = 0x70;
            for(int j = 14,i = 8;j > 0;j-=8,i-=8)
            {

                send[count++] = 0xE6;

                for(int k = j;k >= i;k-=2)
                {
                    send[count++] = 0xE8;
                    send[count++] = (data >> k) & 0x0003;
                    //send[count++]  = 0x77;
                }
            }
            send[count++] = 0xE6;
            if(ps2_rawctrl_command_only(send, count)==0)
                return 0;
        }
    }
    return -1;
}
static int bytes_to_send(unsigned char *InBuffer,int InCount, unsigned short *OutChecksum)
{
    unsigned short data = 0;
    if(extended_ps2_exercise)
        printf("BytesToSend Inside \n");

    for(int i = 0; i < InCount; i+=2)
    {

        if(m_LittleEndia)
            data = ((InBuffer[i+1] << 8) | InBuffer[i]);
        else
            data = ((InBuffer[i] << 8) | InBuffer[i+1]);
        if(extended_ps2_exercise)
            printf("[%d]:0x%.4X ",i,data);

        if (send_word_data(data,support_warpMode)!=0)		// 1.0.0.17_2
            return -1;
        *OutChecksum += data;
    }
    if(extended_ps2_exercise)
        printf("BytesToSend CheckSum.   0x%.4X \n",*OutChecksum);

    return 0;

}
static int get_status(unsigned short *ctrl)
{

    unsigned char Buffer[1] = { 0xE9};
    unsigned char res[3];
    int i;
    for (i=0; i<3; i++)
    {
        if(ps2_rawctrl_command(Buffer, (int)sizeof(Buffer),res,3)>=0)
        {
            if(res[0] == 0xFF) {
                *ctrl = (unsigned short)(res[1] << 8 | res[2]);
                return 0; // IAP Mode
            }
            else if(res[0] == 0x00)
            {
                if(extended_ps2_exercise)
                    printf("GetStatus fail: 0x%x 0x%x 0x%x\n", res[0],res[1],res[2]);

                return -1;
            }
        }
    }
    if(extended_ps2_exercise)
        printf("GetStatus fail...\n");

    return -1;

}
static int flash_one_page(unsigned char *InBuffer,int InCount, unsigned short *PageCheckSum)
{
    unsigned short eCtrl;

    if (set_wrap_mode()!=0)
    {
        if (set_wrap_mode()!=0)
        {
            output_message("FlashOnePage. Set wrap mode fail \n");
            m_FlashHandle.ERROR_CODE = SET_WRAP_MODE_FAIL;
            return -1;
        }
    }

    if (bytes_to_send(InBuffer,InCount,PageCheckSum)!=0)
    {
        output_message("FlashOnePage.   Write page fail \n");
        m_FlashHandle.ERROR_CODE = WRITE_PAGE_FAIL;
        return -1;
    }

    if (send_word_data(*PageCheckSum,support_warpMode)!=0)		// 1.0.0.17_2
    {
        output_message("FlashOnePage.  Send checksum fail  \n");
        m_FlashHandle.ERROR_CODE = SEND_CHECKSUM_FAIL;
        return -1;
    }

    if (reset_wrap_mode()!=0)
    {
        output_message("FlashOnePage.  Reset wrap mode fail \n");
        if(reset_wrap_mode()!=0)
        {
            output_message("FlashOnePage. Retry reset wrap mode fail\n");
            m_FlashHandle.ERROR_CODE = RESET_WRAP_MODE_FAIL;
            return -1;
        }
    }

    usleep(50*1000);

    if(get_status(&eCtrl)!=0)
    {
        refresh_data();
        usleep(50*1000);
        if(get_status(&eCtrl)!=0)
        {
            output_message("FlashOnePage. Get status fail \n");
            m_FlashHandle.ERROR_CODE = GETSTATUS_FAIL;
            return -1;
        }
    }
    if(extended_ps2_exercise)
        printf("FlashOnePage. eCtrl = %x\n", eCtrl);

    if((eCtrl & CTRL_IAP_PageError))
    {
        output_message("FlashOnePage. Check: Page Error  \n");
        m_FlashHandle.ERROR_CODE = IAP_PAGE_ERROR;
        return -1;
    }
    else if((eCtrl & CTRL_IAP_InterfaceError))
    {
        output_message("FlashOnePage. Check: Interface Error \n");
        m_FlashHandle.ERROR_CODE = IAP_INTERFACE_ERROR;
        return -1;
    }

    return 0;
}

static int flash_data_to_rom(FLASH_INFO flashInfo, unsigned short  *FlashCheckSum)
{
    int bFile;
    int IsSuccess = 1;
    unsigned long StartByteAddr = flashInfo.StartWordAddress * 2;
    unsigned long  EndByteAddr = (flashInfo.EndWordAddress * 2) + 1;

    unsigned long long WroteBytes = 0;
    unsigned long long TotalBytes = (EndByteAddr - StartByteAddr) + 1;
    m_FlashHandle.TOTAL_FLASH_SIZE = TotalBytes;

    *FlashCheckSum = 0;

    unsigned char Buffer[512] = {0};
    unsigned int  ReadCount = 0;
    unsigned int PageCount = 0;
    unsigned int ErrorCount = 0;
    unsigned short PageCheckSum = 0;

    if(EndByteAddr < StartByteAddr)
    {
        m_FlashHandle.ERROR_CODE = ERROR_END_BIN_ADDRESS;
        return -1;
    }

    bFile = file_fd;
    if(bFile==-1)
    {
        m_FlashHandle.ERROR_CODE = ERROR_BIN_FILE;
        return -1;
    }

    {
        lseek(bFile,StartByteAddr,SEEK_SET) ;

        do
        {
            if(ErrorCount == 0)
            {
                if(print_progress)
                {
                    printf("\rPage %3d is updated, Total Bytes: %6lld",
                           PageCount, TotalBytes);
                    fflush(stdout);
                }
                //usleep(100);
                ReadCount = read (bFile, Buffer, page_size);

                if(ReadCount == 0)
                    break;
                PageCount++;
            }

            PageCheckSum = 0;
            if(flash_one_page(Buffer, ReadCount, &PageCheckSum)==0)
            {
                ErrorCount = 0;
                WroteBytes += ReadCount;
                m_FlashHandle.CURRENT_ADDRESS = WroteBytes;

                *FlashCheckSum += PageCheckSum;
            }
            else
            {

                ErrorCount++;
                if(ErrorCount <= 2)
                {
                    usleep(1*1000);
                    if(print_message)
                        printf("FlashData2ROM Retry: Flash page[%d].", PageCount);

                }
                else
                {
                    IsSuccess = 0;
                }
            }
        }while(WroteBytes < TotalBytes && IsSuccess);
    }

    return IsSuccess;
}
/*
 * fixit: rewritten.  The original needed AA and 00 in one read() and could wait
 * for minutes.
 */
static int wait_response_AA00(int ResponseTime)
{
    unsigned char c, last = 0xFF;
    int count, timeouts = 0;

    (void)ResponseTime;
    for(count=0; count<64 && timeouts<3; count++)
    {
        if(read_one_data(&c)<=0)
        {
            timeouts++;
            continue;
        }
        if(last==PS2MOUSE_BAT1 && c==PS2MOUSE_BAT2)
            return 0;
        last = c;
    }
    return -1;
}
static int read_iap_checksum(unsigned short* IAPCheckSum)
{
    unsigned char  cmdMain[19] = { 0xE6,0xE8,0x00,0xE8,0x00,0xE8,0x00,0xE8,0x00,0xE6,0xE8,0x00,0xE8,0x00,0xE8,0x02,0xE8,0x02,0xE9};
    unsigned char res[3];

    if(ps2_rawctrl_command(cmdMain, (int)sizeof(cmdMain),res,3)<=0) {
        return -1;
    }

    *IAPCheckSum = res[0] << 8 | res[1];
    if(print_message)
        printf("IAPCheckSum = %x\n", *IAPCheckSum);
    return 0;

}
static int reset_pst()
{
    output_message("reset_pst\n");
    /* fixit: E7 before FF, as Lenovo's updater does in transparent mode */
    unsigned char Commands[2] = { 0xE7, 0xFF};

    if(ps2_rawctrl_command_only(Commands, (int)sizeof(Commands))==0) {

        if(wait_response_AA00(3000)==0)
            return 0;
    }
    m_FlashHandle.ERROR_CODE = RESET_PST_FAIL;
    return -1;
}
static int iap_command()
{
    output_message("IAP Command\n");
    unsigned char Commands[3] = {0xEA,0xEA,0xEA};

    return ps2_rawctrl_command_only(Commands, (int)sizeof(Commands));
}
static int set_flash_key()
{

    if(set_wrap_mode()!=0)
        return -1;
    if (send_word_data(0x1EA5,support_warpMode)!=0)		// 1.0.0.17_2
        return -1;
    if(reset_wrap_mode()!=0)
        return -1;
    return 0;

}
static int enter_iap_mode()
{
    unsigned short ctrl = 0;//1
    output_message("EnterIAPMode\n");

    refresh_data();
    usleep(30*1000);
    if(get_status(&ctrl)!=0)
    {
        if(extended_ps2_exercise)
            printf("ctrl 0x%x \n", ctrl);

        usleep(30*1000);
        refresh_data();
        if(iap_command()!=0)
        {
            m_FlashHandle.ERROR_CODE =  ERROR_IAPCOMMAND;
            return -1;
        }
        usleep(iap_wait_ms*1000);	/* fixit: was always 3000 */
        refresh_data();
        if((send_word_data(0x1EA5,0))!=0)
        {
            m_FlashHandle.ERROR_CODE = ERROR_SETPASSWORD;
            return -1;
        }

        usleep(30*1000);

        if(get_status(&ctrl)!=0)
        {
            refresh_data();
            m_FlashHandle.ERROR_CODE =  ERROR_GETSTATUS;
            return -1;
        }
        if(ctrl & CTRL_CheckPasswordOK)
        {
            if(extended_ps2_exercise)
                printf("CTRL_CheckPassword OK = 0x%x\n", ctrl);

            usleep(200*1000);	// Delay 60ms , Document 是50ms, change to 200 ms
            return RETURN_OK;
        }

    }
    if(set_flash_key()!=0)
    {
        m_FlashHandle.ERROR_CODE =  ERROR_FLASHKEY;
        return -1;
    }
    return RETURN_OK;
}
/*
 * fixit: get through the touchpad to the stick, and see whether the stick runs
 * its firmware or its bootloader.  Safe to repeat.
 */
static int attach_stick()
{
    unsigned short ctrl;

    if(disable_pst()<0)
        return -1;
    if(enter_transparent_mode()<0)
    {
        m_FlashHandle.ERROR_CODE = TRANSPARENT_MODE_FAIL;
        return -1;
    }
    /* that one stopped the touchpad, this one stops the stick */
    if(disable_pst()<0)
        return -1;
    /* only the bootloader answers the status request with FF */
    in_bootloader = (get_status(&ctrl)==0);
    if(in_bootloader)
    {
        output_message("the stick is in its bootloader");
        if(allow_bootloader)
            return 0;
        m_FlashHandle.ERROR_CODE = STICK_IN_BOOTLOADER;
        return -1;
    }
    if(is_elan_pst()<0)
    {
        m_FlashHandle.ERROR_CODE = IS_NOT_ELAN_PST;
        return -1;
    }
    return 0;
}
static int initilize()
{
    if(open_device()<0)
    {
        output_message("Open Device FAIL.\n");
        return -1;
    }
    if(attach_stick()<0)	/* fixit: */
    {
        int error = m_FlashHandle.ERROR_CODE;
        close_device();
        m_FlashHandle.ERROR_CODE = error;
        return -1;
    }
    return 0;

}
static int go_iap_mode()
{
    if(reset_pst()<0)
        return -1;

    disable_pst();

    if(enter_iap_mode()<0)
    {
        reset_pst();
        return -1;
    }
    return 0;

}
static void check_support_wrapmode()
{
    unsigned char cmd[2] = {0xEE, 0xEC};
    if(ps2_rawctrl_command_only(cmd,  (int)sizeof(cmd))==0)
        support_warpMode = 1;
    else
        support_warpMode = 0;
}

static int check_iapchecksum(unsigned short FlashCheckSum)
{
    unsigned short  Checksum = 0;
    for(int i=0; i<5; i++)
    {
        Checksum = 0;
        if(read_iap_checksum(&Checksum)!=0) {
            output_message("FlashData. Read checksum failed.\n");
            m_FlashHandle.ERROR_CODE = ERROR_READ_CHECKSUM;
            return -1;
        }
        if(print_message)
            printf("FlashData. Checksum = %d, FlashCheckSum = %d\n", Checksum, FlashCheckSum);

        if(Checksum == FlashCheckSum) {
            return RETURN_OK;
        }

        if(read_iap_checksum(&Checksum)!=0) {
            output_message("FlashData. Read checksum failed.\n");
            m_FlashHandle.ERROR_CODE = ERROR_READ_CHECKSUM;
        }
        else {
            if(Checksum == FlashCheckSum) {
                return RETURN_OK;
            }
            else {
                m_FlashHandle.ERROR_CODE = ERROR_NOTCORRECT_CHECKSUM;
            }
        }

        usleep(10000);
     }

    if(print_progress)
        printf("FlashData. Checksum is not correct. Checksum = %d, FlashCheckSum = %d\n", Checksum, FlashCheckSum);

    return m_FlashHandle.ERROR_CODE;
}

/*
 * fixit: the image must be made for this stick: 24 KiB, program at word 0x580
 * (the bootloader below it is not written), valid-image mark at the end.
 * tpfw also checks the SHA-256.
 */
static int check_image(const char *file)
{
    static const unsigned char mark[4] = {0xAA,0x55,0xCC,0x33};
    unsigned char tail[6] = {0};
    unsigned short start = 0;
    int ok;

    if(load_bin_file(file, BOOT_CODE_START_ADDRESS, &start)!=0x6000)
        ok = 0;
    else
    {
        ok = start==0x580 && pread(file_fd, tail, 6, 0x6000-6)==6
             && memcmp(tail, mark, 4)==0;
        close(file_fd);
    }
    if(!ok)
        m_FlashHandle.ERROR_CODE = WRONG_IMAGE;
    return ok ? 0 : -1;
}
/*
 * fixit: only a stick like the one read on 2026-12-22: rank B, IC body 2, PS/2,
 * bootloader 7, module 7.  Page size and password depend on these.
 */
static int check_stick()
{
    unsigned char ic = 0, interface = 0, iap = 0, sample = 0;
    unsigned short module = 0;
    int answered = read_iap_version(&ic, &interface, &iap)==0 && ic!=0xFF;

    if(in_bootloader && !answered)
    {
        printf("The bootloader does not tell its version, going on as rank B\n");
        return 0;
    }
    if(answered)
        printf("Stick: rank/body %02x, interface %02x, bootloader %02x%s\n",
               ic, interface, iap, in_bootloader ? ", in its bootloader" : "");
    if(answered && ic==0x22 && interface==0x01 && iap==0x07
       && (in_bootloader || (read_module_id(&sample, &module)==0 && module==0x07)))
        return 0;
    m_FlashHandle.ERROR_CODE = WRONG_STICK;
    return -1;
}
/*
 * fixit: one try at writing the whole image.  Lenovo's updater first uses wrap
 * mode (the stick echoes each byte), then the slower E8 encoding.  It sends the
 * password right after EA EA EA; the original of this program waits 3 s.
 */
static int flash_rom(const char *file, int attempt)
{
    unsigned short app_prog_start;
    unsigned short FlashCheckSum = 0;
    int bin_size, written;
    FLASH_INFO flashInfo;

    m_FlashHandle.ERROR_CODE = RETURN_OK;
    page_size = 64;
    iap_wait_ms = attempt%2==0 ? 50 : 3000;
    if(attempt<2)
        check_support_wrapmode();
    else
        support_warpMode = 0;

    bin_size = load_bin_file(file, BOOT_CODE_START_ADDRESS, &app_prog_start);
    if(bin_size<=0)
        return -1;
    if(go_iap_mode()<0)
    {
        output_message("FlashData. IAP Mode FAIL.\n");
        close(file_fd);
        return -1;
    }

    refresh_data();
    m_FlashHandle.CURRENT_ADDRESS = 0;
    flashInfo.ImagePathFile = file;
    flashInfo.StartWordAddress = app_prog_start;
    flashInfo.EndWordAddress = (unsigned long long)((bin_size / 2) - 1);

    writing_started = 1;
    poll_time_out = POLL_TIMEOUT_FLASH;
    written = flash_data_to_rom(flashInfo, &FlashCheckSum);
    close(file_fd);
    if(written<=0) {
        output_message("FlashData. Flash data to ROM failed.\n");
        return -1;
    }

    /* Lenovo's updater waits up to 3 s for AA 00 here, and goes on without it */
    poll_time_out = 1000;
    wait_response_AA00(3000);
    refresh_data();
    usleep(500*1000);

    if(check_iapchecksum(FlashCheckSum)!=RETURN_OK)
        return -1;

    output_message("FlashData. Complete\n");
    m_FlashHandle.ERROR_CODE = RETURN_OK;
    return RETURN_OK;
}
/* fixit: start the new firmware and ask for its version */
static int read_new_version(unsigned char *ver)
{
    for(int i=0; i<5; i++)
    {
        usleep(500*1000);
        refresh_data();
        reset_pst();
        if(attach_stick()==0 && !in_bootloader && read_fw_version(ver)==0)
            return 0;
    }
    return -1;
}
/*
 * fixit: the whole update.  Returns 0 when done and verified, 1 when nothing was
 * written, 2 when the stick may be left without firmware; running it again then
 * picks up from the bootloader.
 */
static int update()
{
    static const int ignored[] = {SIGINT,SIGTERM,SIGHUP,SIGQUIT,SIGTSTP,SIGPIPE};
    const int tries = 4;
    unsigned char unwrap = 0xEC, ver = 0;
    int attempt, done = 0;

    for(unsigned i=0; i<sizeof(ignored)/sizeof(ignored[0]); i++)
        signal(ignored[i], SIG_IGN);
    allow_bootloader = 1;
    if(check_image(firmware_binaryB)<0)
    {
        printf("Unusable image %s : %d\n", firmware_binaryB, m_FlashHandle.ERROR_CODE);
        return 1;
    }
    if(initilize()<0)
    {
        printf("Can not reach the stick : %d\n", m_FlashHandle.ERROR_CODE);
        return 1;
    }
    if(check_stick()<0)
    {
        printf("Not the stick this image is for : %d\n", m_FlashHandle.ERROR_CODE);
        close_device();
        return 1;
    }

    for(attempt=0; attempt<tries && !done; attempt++)
    {
        if(attempt>0)
        {
            sleep(1);
            refresh_data();
            ps2_rawctrl_command_only(&unwrap, 1);
            if(attach_stick()<0)
            {
                printf("Try %d: can not reach the stick : %d\n", attempt+1, m_FlashHandle.ERROR_CODE);
                continue;
            }
        }
        printf("Try %d of %d\n", attempt+1, tries);
        done = flash_rom(firmware_binaryB, attempt)==RETURN_OK;
        if(!done)
            printf("\nTry %d failed : %d\n", attempt+1, m_FlashHandle.ERROR_CODE);
    }
    if(!done && !writing_started)
    {
        close_device();
        printf("Update FAILED, nothing was written\n");
        return 1;
    }
    if(!done)
    {
        int runs = read_new_version(&ver)==0;
        close_device();
        if(runs)
            printf("Update FAILED, but the stick runs firmware %x\n", ver);
        else
            printf("Update FAILED, the stick has no complete firmware\n");
        return 2;
    }
    printf("\nAll pages written, the stick's checksum is correct\n");
    if(read_new_version(&ver)<0)
    {
        close_device();
        printf("Update FAILED, the new firmware does not answer\n");
        return 2;
    }
    close_device();
    printf("New firmware version: %x\n", ver);
    return 0;
}

static void get_fw_version()
{
    unsigned char fw_ver;
    if(initilize()<0)
    {
        if(print_progress)
            printf("\nInitilize Device Fail : %d\n", m_FlashHandle.ERROR_CODE);
        else
            printf("%d\n", m_FlashHandle.ERROR_CODE);
        //enable_pst();
        return ;
    }
    if(read_fw_version(&fw_ver)<0)
    {
        if(print_progress)
            printf("\nRead Firmware Version Fail : %d\n", m_FlashHandle.ERROR_CODE);
        else
            printf("%d\n", m_FlashHandle.ERROR_CODE);
        enable_pst();
        close_device();
        return ;

    }
    printf("%x\n", fw_ver);

    enable_pst();
    close_device();
    //printf("close_device()");
    return ;
}
/*
 * fixit: read-only rehearsal of the first step of flashing.  Reset the stick
 * and check that it, not the touchpad, still answers.
 */
static void test_reset()
{
    unsigned char fw_ver;

    if(initilize()<0)
    {
        printf("%d\n", m_FlashHandle.ERROR_CODE);
        return;
    }
    if(reset_pst()<0)
        printf("%d\n", m_FlashHandle.ERROR_CODE);
    else if(disable_pst()<0 || is_elan_pst()<0)
        printf("%d\n", IS_NOT_ELAN_PST);
    else if(read_fw_version(&fw_ver)<0)
        printf("%d\n", m_FlashHandle.ERROR_CODE);
    else
        printf("%x\n", fw_ver);
    close_device();
}
static void get_module_id()
{
    unsigned char sample_ver;
    unsigned short uniqid;
    if(initilize()<0)
    {
        if(print_progress)
            printf("\nInitilize Device Fail : %d\n", m_FlashHandle.ERROR_CODE);
        else
            printf("%d\n", m_FlashHandle.ERROR_CODE);
        //enable_pst();
        return ;
    }

    if(read_module_id(&sample_ver, &uniqid)<0) {
        if(print_progress)
            printf("\nRead Module ID Fail : %d\n", m_FlashHandle.ERROR_CODE);
        else
            printf("%d\n", m_FlashHandle.ERROR_CODE);
        enable_pst();
        close_device();
        return;

    }
    printf("%x\n", uniqid);
    enable_pst();
    close_device();
    return ;
}


int main(int argc, char *argv[])
{
    setvbuf(stdout, NULL, _IOLBF, 0);	/* fixit: tpfw follows the log */

    int state=parse_cmdline(argc, argv);

    if(state==GET_FWVER_STATE)
    {
        get_fw_version();
        return 0;
    }
    else if(state==GET_MODULEID_STATE)
    {
        get_module_id();
        return 0;
    }
    else if(state==GET_SWVER_STATE)
    {
	printf("Version: %s.%s\n", VERSION, VERSION_SUB);
	return 0;
    }
    else if(state==CREATE_SERIO_STATE)
    {
	create_serio();
	return 0;
    }
    else if(state==REMOVE_SERIO_STATE)
    {
	remove_serio();
	return 0;
    }
    else if(state==TEST_RESET_STATE)	/* fixit: */
    {
	test_reset();
	return 0;
    }
    else if(state==LEAVE_TRANSPARENT_STATE)	/* fixit: */
    {
	int result;
	if(open_device()<0)
	    return 1;
	disable_pst();
	transparent_mode = 1;	/* it may be */
	result = leave_transparent_mode();
	transparent_mode = 0;
	close_device();
	return result<0;
    }
    else if(state==-1)
    {
        return 0;
    }

    return update();	/* fixit: */
}
