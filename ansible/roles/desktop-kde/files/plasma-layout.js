// Layout C (#2182): app groups down the left edge, a sidebar on the right.
// plasma-layout fills in the @...@ values and runs this in Plasma's shell.
// It never reads a panel's height or hiding: for a panel whose screen is
// unplugged that read crashes the shell (Plasma 6.8.4, 2026-12-26).
const laptop = @LAPTOP@;

function set(widget, group, values) {
    widget.currentConfigGroup = group;
    for (const key in values) widget.writeConfig(key, values[key]);
    widget.reloadConfig();
    return widget;
}

function monitor(panel, face, title, sensors) {
    const w = panel.addWidget("org.kde.plasma.systemmonitor");
    set(w, ["Appearance"], {chartFace: "org.kde.ksysguard." + face, title: title});
    set(w, ["Sensors"], {highPrioritySensorIds: JSON.stringify(sensors)});
    return set(w, ["SensorLabels"], {
        "cpu/all/usage": "Processor", "gpu/all/usage": "Graphics",
        "memory/physical/usedPercent": "Memory", "disk/all/usedPercent": "Disk space",
        "network/all/download": "Down", "network/all/upload": "Up"
    });
}

const rail = new Panel;
rail.location = "left";
rail.lengthMode = "fill";
rail.height = laptop ? 72 : 84;
rail.floating = false;
rail.addWidget("org.kde.plasma.kickoff");
for (const [title, apps] of @GROUPS@) {
    set(rail.addWidget("dev.bezaforge.appgroup"), ["General"],
        {title: title, apps: apps, columns: 4, showLabel: true});
}
rail.addWidget("org.kde.plasma.marginsseparator");
set(rail.addWidget("org.kde.plasma.icontasks"), ["General"], {launchers: @PINNED@});
rail.addWidget("org.kde.plasma.panelspacer");

const side = new Panel;
side.location = "right";
side.alignment = "center";
side.lengthMode = "fill";
side.height = laptop ? 300 : 340;
side.floating = true;
side.hiding = laptop ? "autohide" : "none";
set(side.addWidget("org.kde.plasma.digitalclock"), ["Appearance"],
    {showDate: true, dateFormat: "longDate"});
side.addWidget("dev.bezaforge.month");
monitor(side, "horizontalbars", "System",
    ["cpu/all/usage", "gpu/all/usage", "memory/physical/usedPercent", "disk/all/usedPercent"]);
monitor(side, "linechart", "Processor and graphics", ["cpu/all/usage", "gpu/all/usage"]);
if (!laptop) {
    monitor(side, "linechart", "Memory", ["memory/physical/usedPercent"]);
    monitor(side, "linechart", "Disk activity", ["disk/all/read", "disk/all/write"]);
}
monitor(side, "linechart", "Network", ["network/all/download", "network/all/upload"]);
side.addWidget("org.kde.plasma.mediacontroller");
side.addWidget("org.kde.plasma.panelspacer");
side.addWidget("org.kde.plasma.systemtray");

const groups = rail.widgets("dev.bezaforge.appgroup").length;
print(panels().length === 2 && groups === @COUNT@ ? "layout ok"
    : panels().length + " panels and " + groups + " groups");
