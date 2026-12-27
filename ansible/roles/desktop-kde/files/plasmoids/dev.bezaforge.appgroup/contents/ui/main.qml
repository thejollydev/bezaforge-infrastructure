import QtQuick
import QtQuick.Layouts
import org.kde.plasma.plasmoid
import org.kde.plasma.core as PlasmaCore
import org.kde.plasma.components as PC
import org.kde.plasma.extras as Extras
import org.kde.kirigami as Kirigami
import org.kde.plasma.private.kicker as Kicker

PlasmoidItem {
    id: root
    readonly property var cfg: Plasmoid.configuration
    readonly property bool list: cfg.style === "list"
    readonly property int cell: Kirigami.Units.gridUnit * cfg.cellUnits
    readonly property int cellW: list ? Kirigami.Units.gridUnit * 13 : cell
    readonly property int cellH: list ? Kirigami.Units.gridUnit * 2.1 : cell
    readonly property bool below: cfg.showLabel && cfg.labelBelow
    readonly property bool onDesktop: Plasmoid.formFactor === PlasmaCore.Types.Planar
    Plasmoid.icon: cfg.icon
    Plasmoid.title: cfg.title
    toolTipMainText: cfg.title
    toolTipSubText: ""
    preferredRepresentation: onDesktop ? fullRepresentation : compactRepresentation

    Kicker.SimpleFavoritesModel { id: apps; favorites: root.cfg.apps }


    component GroupIcon: Item {
        id: gi
        Kirigami.Icon { anchors.fill: parent; visible: root.cfg.icon !== ""; source: root.cfg.icon }
        Rectangle {
            anchors.fill: parent; visible: root.cfg.icon === ""; radius: width * 0.22
            color: Qt.alpha(Kirigami.Theme.textColor, 0.13)
            Grid {
                anchors.centerIn: parent; columns: 2; spacing: gi.width * 0.06
                Repeater { model: apps
                    Kirigami.Icon { required property int index; required property var model; visible: index < 4; source: model.decoration; width: gi.width * 0.38; height: width } }
            }
        }
    }

    compactRepresentation: MouseArea {
        id: compact
        readonly property bool vert: Plasmoid.formFactor === PlasmaCore.Types.Vertical
        hoverEnabled: true
        Layout.minimumWidth: vert ? 0 : (root.below ? Math.max(height * 0.95, belowLabel.implicitWidth + Kirigami.Units.largeSpacing) : root.cfg.showLabel ? row.implicitWidth + Kirigami.Units.largeSpacing * 2 : height)
        Layout.minimumHeight: vert ? (root.cfg.showLabel ? col.implicitHeight + Kirigami.Units.largeSpacing : width) : 0
        Accessible.name: root.cfg.title
        Accessible.role: Accessible.Button
        property bool wasExpanded
        onPressed: wasExpanded = root.expanded
        onClicked: root.expanded = !wasExpanded
        GroupIcon { anchors.centerIn: parent; visible: !root.cfg.showLabel; width: Math.min(parent.width, parent.height); height: width }
        RowLayout {
            id: row; anchors.centerIn: parent; visible: root.cfg.showLabel && !root.below && !compact.vert; spacing: Kirigami.Units.smallSpacing
            height: parent.height
            GroupIcon { visible: root.cfg.icon !== ""; implicitWidth: Kirigami.Units.iconSizes.smallMedium; implicitHeight: implicitWidth }
            PC.Label { text: root.cfg.title }
        }
        ColumnLayout {
            anchors.fill: parent; visible: root.below && !compact.vert; spacing: 1
            Item { Layout.fillWidth: true; Layout.fillHeight: true
                GroupIcon { anchors.centerIn: parent; height: parent.height; width: height } }
            PC.Label { id: belowLabel; Layout.alignment: Qt.AlignHCenter; text: root.cfg.title; font: Kirigami.Theme.smallFont }
        }
        ColumnLayout {
            id: col; anchors.centerIn: parent; width: parent.width; visible: root.cfg.showLabel && compact.vert; spacing: 2
            GroupIcon { Layout.alignment: Qt.AlignHCenter; implicitWidth: Kirigami.Units.iconSizes.large; implicitHeight: implicitWidth }
            PC.Label { Layout.fillWidth: true; horizontalAlignment: Text.AlignHCenter; text: root.cfg.title; font: Kirigami.Theme.smallFont; elide: Text.ElideRight }
        }
    }

    fullRepresentation: Item {
        readonly property int cols: Math.max(1, Math.min(root.cfg.columns, apps.count))
        readonly property int rows: Math.ceil(apps.count / cols)
        implicitWidth: cols * root.cellW + Kirigami.Units.largeSpacing * 2
        implicitHeight: heading.implicitHeight + rows * root.cellH + Kirigami.Units.largeSpacing * 3
        Layout.preferredWidth: implicitWidth; Layout.preferredHeight: implicitHeight
        Layout.minimumWidth: implicitWidth; Layout.minimumHeight: implicitHeight
        Layout.maximumWidth: implicitWidth; Layout.maximumHeight: implicitHeight
        Kirigami.Heading { id: heading; level: 3; text: root.cfg.title; x: Kirigami.Units.largeSpacing * 1.5; y: Kirigami.Units.largeSpacing }
        GridView {
            id: grid
            anchors { top: heading.bottom; topMargin: Kirigami.Units.largeSpacing; horizontalCenter: parent.horizontalCenter; bottom: parent.bottom }
            width: parent.cols * root.cellW; cellWidth: root.cellW; cellHeight: root.cellH; interactive: false; focus: true
            keyNavigationEnabled: true; currentIndex: -1; model: apps
            highlight: Extras.Highlight { visible: grid.currentIndex >= 0 }
            highlightMoveDuration: 0
            Keys.onReturnPressed: if (currentIndex >= 0) currentItem.launch()
            delegate: MouseArea {
                required property int index
                required property var model
                width: root.cellW; height: root.cellH; hoverEnabled: true
                function launch() { apps.trigger(index, "", null); if (!root.onDesktop) root.expanded = false }
                onEntered: grid.currentIndex = index
                onExited: if (grid.currentIndex === index) grid.currentIndex = -1
                onClicked: launch()
                Accessible.name: model.display; Accessible.role: Accessible.Button
                RowLayout {
                    visible: root.list; anchors.fill: parent; anchors.leftMargin: Kirigami.Units.largeSpacing; anchors.rightMargin: Kirigami.Units.largeSpacing; spacing: Kirigami.Units.largeSpacing
                    Kirigami.Icon { source: model.decoration; implicitWidth: Kirigami.Units.iconSizes.smallMedium; implicitHeight: implicitWidth }
                    PC.Label { Layout.fillWidth: true; text: model.display; elide: Text.ElideRight }
                }
                ColumnLayout {
                    visible: !root.list
                    anchors.fill: parent; anchors.margins: Kirigami.Units.smallSpacing; spacing: Kirigami.Units.smallSpacing
                    Kirigami.Icon { Layout.alignment: Qt.AlignHCenter; Layout.topMargin: Kirigami.Units.smallSpacing; source: model.decoration; implicitWidth: Kirigami.Units.iconSizes.large; implicitHeight: implicitWidth }
                    PC.Label { Layout.fillWidth: true; Layout.fillHeight: true; text: model.display; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignTop; wrapMode: Text.Wrap; maximumLineCount: 2; elide: Text.ElideRight }
                }
            }
        }
    }
}
