# ros2_launch_manager

[![ROS 2](https://img.shields.io/badge/ROS_2-Lyrical_%7C_Kilted_%7C_Jazzy-blue?logo=ros)](https://docs.ros.org)
[![CI](https://github.com/adityakamath/ros2_launch_manager/actions/workflows/ci.yml/badge.svg)](https://github.com/adityakamath/ros2_launch_manager/actions/workflows/ci.yml)
[![Platform](https://img.shields.io/badge/Platform-Linux_%7C_macOS-lightgrey)](#set-it-up-and-try-it)
[![License](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)

Start and stop a configured list of launch files from any ROS 2 client: a web page, a button, a script or a phone.

> [!WARNING]
> The manager has no authentication. Everyone who can reach your ROS graph (or the router or bridge in front of it)
> can start and stop the listed entries, change their options and, if you enable it, upload files.
> Run it only on a network that you trust.

- Robot agnostic: all names, files and limits come from one parameter file.
- RMW agnostic: it uses only `rclpy`. No middleware settings are in the code.
- Standard interfaces only: `std_srvs`, `std_msgs`, `diagnostic_msgs` and parameters. No custom messages.
- Linux and macOS. Windows is not supported yet.

## Set it up and try it

These steps need ROS 2 Jazzy, Kilted or Lyrical on Linux, or on macOS through
[RoboStack](https://robostack.github.io/) with Pixi. On macOS, run the commands inside `pixi shell`, with
`source install/setup.bash` after each build.

### 1. Build

```bash
mkdir -p ~/ros2_ws/src
git clone https://github.com/adityakamath/ros2_launch_manager ~/ros2_ws/src/ros2_launch_manager
cd ~/ros2_ws
```

On Linux, install the dependencies. RoboStack users add them with `pixi add` instead.

```bash
rosdep install --from-paths src -y --ignore-src
```

```bash
colcon build --packages-select ros2_launch_manager
source install/setup.bash
```

### 2. Write a config file

This one needs no robot and no other package. Save it as `~/launch_manager.yaml`:

```yaml
/**:
  ros__parameters:
    entries: [demo]
    demo:
      command: [ros2, topic, pub, /chatter, std_msgs/msg/String, "{data: hello}"]
      ready_after: 2.0
```

To start a launch file, replace `command` with `launch: [package, file]`.

### 3. Check it and run the manager

```bash
ros2 run ros2_launch_manager cli check --config ~/launch_manager.yaml
```

It prints `ok: demo`.

```bash
ros2 run ros2_launch_manager manager --ros-args --params-file ~/launch_manager.yaml
```

### 4. Start and stop from a second terminal

Source the workspace there too.

```bash
ros2 service call /launch_manager/demo std_srvs/srv/SetBool "{data: true}"
```

```bash
ros2 topic echo --once /launch_manager/state
```

```bash
ros2 topic echo --once /chatter
```

```bash
ros2 service call /launch_manager/stop std_srvs/srv/Trigger
```

Stop the manager with Ctrl-C. It stops what it started.

You can also run the manager from a launch file:

```bash
ros2 launch ros2_launch_manager manager.launch.py config_file:=$HOME/launch_manager.yaml
```

It takes `namespace:=robot1` too.

### 5. Use it on your robot

1. Add one entry for each launch file. See [Configuration](#configuration) and [config/example.yaml](config/example.yaml).
2. Set `ready_node` to a node that appears when the launch is up.
3. Add a guard for a battery or another limit, and a `before_stop` hook for an emergency stop, if the robot has them.
4. [Start the manager with the computer](#start-with-the-computer).
5. Call the services from your client. A web page can use a bridge such as rosbridge or zenoh-ros-web.

### Run the tests

```bash
cd ~/ros2_ws
colcon test --packages-select ros2_launch_manager && colcon test-result --verbose
```

## Interface

| Name | Type | Use |
|---|---|---|
| `~/<entry>` | `std_srvs/SetBool` | `true` starts the entry, `false` stops it |
| `~/stop` | `std_srvs/Trigger` | stops everything that runs |
| `~/state` | `diagnostic_msgs/DiagnosticArray` | state of each entry and guard, every second |
| `~/upload` | `std_msgs/UInt8MultiArray` | only when an option takes uploads |
| `<entry>.<option>.value` | parameter | the chosen value of an option |

All other parameters are read only while the manager runs.

In `~/state`, `hardware_id` is `entry`, `guard` or `upload`.

- Entry: `message` is the state (`stopped`, `starting`, `running`, `stopping`, `external`) or the reason of a failure.
  Values: `state`, `group`, `value:<option>`, `choice:<option>` (once per choice), `log`, `running:<option>`.
- Guard: `message` is `ok`, `warn`, `block` or `unknown`. Values: `value`, `on_unknown`, `data:<field>` for each field in `report`.

`external` means that the ready node exists but this manager did not start it. With `stop_external`, the value
`stoppable` is `true`, and `false` on `~/<entry>` stops it: the manager runs `before_stop`, then sends SIGINT and,
if needed, SIGTERM and SIGKILL to the `ros2 launch <package> <file>` process and all processes below it. `~/stop` stops only what the manager started.

## Configuration

Check a file without starting anything:

```bash
ros2 run ros2_launch_manager cli check --config my.yaml
```

Start the file with `/**:` so that it loads in any namespace and with any node name.

### Manager

| Parameter | Default | Meaning |
|---|---|---|
| `entries` | required | names of the entries |
| `hooks`, `guards` | `[]` | names of the hooks and guards |
| `log_dir` | ROS log folder | one log file per start |
| `log_keep` | `10` | log files kept per entry |
| `state_period` | `1.0` | seconds between state messages |

### Entry: `<entry>.…`

| Parameter | Default | Meaning |
|---|---|---|
| `launch` | | `[package, file]` |
| `command` | | a command list, instead of `launch` |
| `args` | `[]` | fixed launch arguments |
| `options` | `[]` | names of options |
| `group` | `default` | one entry of a group runs at a time; other groups run beside it |
| `ready_node` | | the entry is `running` when this node appears |
| `ready_after` | `3.0` | seconds, used without `ready_node` |
| `guards` | all | guards of this entry |
| `before_start`, `before_stop`, `after_stop` | `[]` | hooks |
| `restart`, `max_restarts` | `never`, `3` | `on_failure` restarts a launch that fails |
| `autostart` | `false` | start with the manager |
| `start_topic`, `stop_topic` | | `std_msgs/Bool`; acts on a change from false to true |
| `stop_timeout` | `30.0` | seconds before the next, stronger signal |
| `stop_external` | `false` | also stop this launch when something else started it (same user only) |

### Option: `<entry>.<option>.…`

A client can only select a listed choice. The manager adds `<arg>:=<value>` to the command.

| Parameter | Meaning |
|---|---|
| `choices` | a fixed list |
| `dirs_in`, `required_file` | or: each folder in `dirs_in` that contains `required_file`. `~` and `$VAR` are expanded, so a path can follow a workspace (`$WS/maps`); set the variable in the service with `cli install --env WS=...` |
| `arg` | launch argument name (default: the option name) |
| `default` | first value (default: none, so a client must choose) |
| `upload.files` | accept new folders made of exactly these files (needs `dirs_in`) |
| `upload.max_bytes` | largest file, default 2000000 |
| `upload.check` | command that gets the new folder; a non-zero exit rejects it |

To upload, publish one message per file on `~/upload`, with the label `<entry>/<option>/<folder>/<file>` in
`layout.dim[0].label`. The folder becomes a choice when all files have arrived. Existing folders are never changed.

### Guard: `<guard>.…`

A guard returns `ok`, `warn`, `block` or `unknown`. `block` refuses a start.

| Parameter | Meaning |
|---|---|
| `source` | `topic` (`topic`, `type`, `field`), `file` (JSON: `path`, `field`), `command` (exit 0 ok, 1 warn, else block) |
| `warn_below`, `block_below`, `warn_above`, `block_above`, `warn_values`, `block_values` | limits |
| `ignore_if.field`, `ignore_if.values` | ignore the limits, for example while a battery charges |
| `report` | more fields of the message or file to publish, for a user interface |
| `max_age` | older data is `unknown` (default 10 s) |
| `on_unknown` | `ignore`, `warn` (default) or `block` |
| `on_block` | `warn` (default) or `stop`, which stops a running entry |

No guard, no check: a robot without a battery monitor needs no battery settings.

### Hook: `<hook>.…`

| Parameter | Meaning |
|---|---|
| `type` | `trigger` (default), `set_bool`, `command` |
| `service`, `value` | for `trigger` and `set_bool` |
| `command` | for `command` |
| `timeout` | seconds, default 2 |

A failed `before_start` hook cancels the start. A failed `before_stop` hook never blocks a stop.

## Namespaces

A robot with a global namespace needs one manager in that namespace:

```bash
ros2 run ros2_launch_manager manager --ros-args -r __ns:=/robot1 --params-file my.yaml
```

```yaml
/**:
  ros__parameters:
    entries: [bringup]
    bringup:
      launch: [my_bringup, robot.launch.py]
      args: ["namespace:={namespace}"]
      ready_node: controller_manager
      before_stop: [estop]
    hooks: [estop]
    estop: {service: emergency_stop, type: set_bool}
```

- The services and topics of the manager move to `/robot1/launch_manager/...`.
- Write `ready_node`, hook services, guard topics and trigger topics **without** a leading slash. They are then in the
  namespace of the manager. A name with a leading slash is used as written.
- A launch file does not get the namespace by itself. Give it with `{namespace}` in `args` or `command`
  (`robot1`, without slashes). An argument such as `namespace:={namespace}` is left out when there is no namespace.
- Log files are in `<ROS log folder>/robot1/launch_manager`.
- Use `--namespace robot1` with `cli install`, `uninstall` and `stop-all`. Each namespace gets its own service.

## Extend it

Another package can add a guard source or a hook type. The manager finds it through a Python entry point:

```python
# setup.py of your package
entry_points={'ros2_launch_manager.guards': ['disk = my_pkg.disk:source']}
```

```python
import shutil


def source(rule, node):
    """Return a function that gives (level, value). rule.options holds your parameters."""
    def read():
        free = shutil.disk_usage(rule.options.get('mount', '/')).free / 1e9
        return ('block' if free < 1 else 'ok'), free
    return read
```

A hook type is the same: `factory(rule, node)` returns a function that returns `True` when it worked. Use the group
`ros2_launch_manager.hooks`. For a custom trigger, write any node that calls `~/<entry>`.

## Start with the computer

```bash
ros2 run ros2_launch_manager cli install --config ~/my.yaml --dry-run
```

Remove `--dry-run` to install. Linux writes a systemd unit (run with `sudo -E`). macOS writes a LaunchAgent, which
starts at login, not at boot; from Pixi, run it in `pixi run` or `pixi shell`.

The service gets the ROS and middleware variables of your shell (`RMW_IMPLEMENTATION`, `ROS_DOMAIN_ID`,
discovery and middleware config files). Add more with `--env KEY=VALUE`. A middleware that needs a router or daemon
must have it running; the manager does not start one.

`--name`, `--node` and `--namespace` allow more than one manager on a computer.
`cli uninstall` removes the service.

## Safety

- Commands come only from the parameter file. No shell is used.
- Stop order: `before_stop` hooks, SIGINT, SIGTERM, SIGKILL.
- If the manager crashes, a small watcher process stops its launches.
- This is not an emergency stop. Do not use it in place of one.

## Keywords

ROS 2, robotics, launch files, launch manager, process supervisor, robot bringup, safety guards, systemd, launchd,
Pixi

## License

[Apache-2.0](LICENSE). Made by [Kamath Robotics](https://kamathrobotics.com).
