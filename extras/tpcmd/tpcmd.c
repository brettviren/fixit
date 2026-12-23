// SPDX-License-Identifier: GPL-2.0
/*
 * tpcmd - send raw PS/2 commands to a TrackPoint.
 *
 * Linux exposes only "sensitivity" and "press_to_select" for non-IBM
 * (Elan, ALPS, NXP, ...) TrackPoints, and serio_raw can not bind to the
 * pass-through port such TrackPoints sit on.  This serio driver binds there
 * (manually, in place of psmouse) and offers one sysfs file:
 *
 *   /sys/bus/serio/devices/serioN/tpcmd/command
 *
 * Write hex bytes: the command byte, its parameter bytes and optionally
 * "rN" for the number of response bytes, e.g. "e2 47 23 80" or "e2 80 23 r1".
 * Read back the result of the last command: "ok [bytes...]" or "error <errno>".
 *
 *   echo -n tpcmd   > /sys/bus/serio/devices/serio2/drvctl
 *   echo e2 51      > /sys/bus/serio/devices/serio2/tpcmd/command
 *   echo -n psmouse > /sys/bus/serio/devices/serio2/drvctl
 */

#include <linux/kernel.h>
#include <linux/module.h>
#include <linux/serio.h>
#include <linux/libps2.h>
#include <linux/slab.h>
#include <linux/mutex.h>

#define TPCMD_MAX 15	/* nibble limit of MAKE_PS2_CMD counts */

struct tpcmd {
	struct ps2dev ps2dev;
	struct mutex lock;
	int error;
	unsigned int nresp;
	u8 resp[TPCMD_MAX + 1];
};

static enum ps2_disposition tpcmd_pre_receive(struct ps2dev *ps2dev, u8 data,
					      unsigned int flags)
{
	if (flags & (SERIO_PARITY | SERIO_TIMEOUT))
		return PS2_ERROR;
	return PS2_PROCESS;
}

static void tpcmd_receive(struct ps2dev *ps2dev, u8 data)
{
	/* Stray movement bytes outside of a command: drop them. */
}

static ssize_t command_show(struct device *dev, struct device_attribute *attr,
			    char *buf)
{
	struct tpcmd *tp = serio_get_drvdata(to_serio_port(dev));
	ssize_t len;
	unsigned int i;

	mutex_lock(&tp->lock);
	if (tp->error) {
		len = sysfs_emit(buf, "error %d\n", tp->error);
	} else {
		len = sysfs_emit(buf, "ok");
		for (i = 0; i < tp->nresp; i++)
			len += sysfs_emit_at(buf, len, " %02x", tp->resp[i]);
		len += sysfs_emit_at(buf, len, "\n");
	}
	mutex_unlock(&tp->lock);
	return len;
}

static ssize_t command_store(struct device *dev, struct device_attribute *attr,
			     const char *buf, size_t count)
{
	struct tpcmd *tp = serio_get_drvdata(to_serio_port(dev));
	u8 param[TPCMD_MAX + 1] = { 0 };
	unsigned int nparam = 0, nresp = 0, cmd = 0, val;
	bool have_cmd = false;
	char *copy, *p, *tok;
	int error = 0;

	copy = kstrndup(buf, count, GFP_KERNEL);
	if (!copy)
		return -ENOMEM;
	p = copy;
	while ((tok = strsep(&p, " \t\n")) != NULL) {
		if (!*tok)
			continue;
		if (tok[0] == 'r') {
			if (kstrtouint(tok + 1, 10, &val) || val > TPCMD_MAX) {
				error = -EINVAL;
				break;
			}
			nresp = val;
		} else if (kstrtouint(tok, 16, &val) || val > 0xff) {
			error = -EINVAL;
			break;
		} else if (!have_cmd) {
			cmd = val;
			have_cmd = true;
		} else if (nparam < TPCMD_MAX) {
			param[nparam++] = val;
		} else {
			error = -E2BIG;
			break;
		}
	}
	kfree(copy);
	if (!error && !have_cmd)
		error = -EINVAL;
	if (error)
		return error;

	mutex_lock(&tp->lock);
	tp->error = ps2_command(&tp->ps2dev, param,
				(nparam << 12) | (nresp << 8) | cmd);
	tp->nresp = tp->error ? 0 : nresp;
	memcpy(tp->resp, param, sizeof(tp->resp));
	mutex_unlock(&tp->lock);
	return count;
}

static DEVICE_ATTR_RW(command);

static struct attribute *tpcmd_attrs[] = {
	&dev_attr_command.attr,
	NULL
};

static const struct attribute_group tpcmd_group = {
	.name = "tpcmd",
	.attrs = tpcmd_attrs,
};

static int tpcmd_connect(struct serio *serio, struct serio_driver *drv)
{
	struct tpcmd *tp;
	int error;

	tp = kzalloc(sizeof(*tp), GFP_KERNEL);
	if (!tp)
		return -ENOMEM;
	mutex_init(&tp->lock);
	ps2_init(&tp->ps2dev, serio, tpcmd_pre_receive, tpcmd_receive);
	serio_set_drvdata(serio, tp);

	error = serio_open(serio, drv);
	if (error)
		goto err_free;

	/* Stop the stick streaming movement packets while we talk to it. */
	ps2_command(&tp->ps2dev, NULL, 0x00f5);

	error = sysfs_create_group(&serio->dev.kobj, &tpcmd_group);
	if (error)
		goto err_close;
	return 0;

err_close:
	serio_close(serio);
err_free:
	serio_set_drvdata(serio, NULL);
	kfree(tp);
	return error;
}

static void tpcmd_disconnect(struct serio *serio)
{
	struct tpcmd *tp = serio_get_drvdata(serio);

	sysfs_remove_group(&serio->dev.kobj, &tpcmd_group);
	serio_close(serio);
	serio_set_drvdata(serio, NULL);
	kfree(tp);
}

static const struct serio_device_id tpcmd_ids[] = {
	{ .type = SERIO_PS_PSTHRU, .proto = SERIO_ANY, .id = SERIO_ANY, .extra = SERIO_ANY },
	{ .type = SERIO_8042, .proto = SERIO_ANY, .id = SERIO_ANY, .extra = SERIO_ANY },
	{ 0 }
};
MODULE_DEVICE_TABLE(serio, tpcmd_ids);

static struct serio_driver tpcmd_drv = {
	.driver = {
		.name = "tpcmd",
	},
	.description = "Raw TrackPoint command access",
	.id_table = tpcmd_ids,
	.interrupt = ps2_interrupt,
	.connect = tpcmd_connect,
	.disconnect = tpcmd_disconnect,
	.manual_bind = true,
};

module_serio_driver(tpcmd_drv);

MODULE_DESCRIPTION("Send raw PS/2 commands to a TrackPoint");
MODULE_LICENSE("GPL");
