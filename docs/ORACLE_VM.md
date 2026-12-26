# The Oracle collector VPS

The collector runs on the Always Free VM in Oracle Cloud, India West (Mumbai). Open Compute, Instances to check its current state. The VM also hosts the GPT editor, which the [factory repo](https://github.com/dvajjala-ui/stickerdock-factory) owns.

To inspect the guest, use the owner's existing SSH key. Find the current address in the Oracle console. A login to the Oracle website gives access to the dashboard.

After signing in to the guest, use these read-only checks:

```sh
systemctl --user status handnavigate-browser.service
systemctl --user list-timers 'stickerdock-editor-*'
journalctl --user -u handnavigate-browser.service -n 40 --no-pager
```

The [free VM runbook](../deploy/free-vm/README.md) covers the collector setup and browser session. Preserve its configuration, saved profile and collection schedule when updating it.
