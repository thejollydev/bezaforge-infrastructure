import QtQuick
import QtQuick.Layouts
import org.kde.plasma.plasmoid
import org.kde.plasma.components as PC
import org.kde.kirigami as Kirigami

PlasmoidItem {
    id: root
    property date now: new Date()
    readonly property int first: Qt.locale().firstDayOfWeek % 7
    readonly property int lead: (new Date(now.getFullYear(), now.getMonth(), 1).getDay() - first + 7) % 7
    readonly property int days: new Date(now.getFullYear(), now.getMonth() + 1, 0).getDate()
    Timer { interval: 60000; running: true; repeat: true; onTriggered: root.now = new Date() }
    preferredRepresentation: fullRepresentation
    fullRepresentation: Item {
        Layout.minimumHeight: Kirigami.Units.gridUnit * 10.5; Layout.preferredHeight: Layout.minimumHeight; Layout.maximumHeight: Layout.minimumHeight
        Layout.fillWidth: true
        Grid {
            anchors.fill: parent; anchors.margins: Kirigami.Units.largeSpacing; columns: 7
            Repeater {
                model: 7 + root.lead + root.days
                Item {
                    required property int index
                    readonly property int day: index - 6 - root.lead
                    readonly property bool today: day === root.now.getDate()
                    width: parent.width / 7; height: parent.height / 7
                    Rectangle { anchors.centerIn: parent; visible: parent.today; width: Math.min(parent.width, parent.height * 1.5); height: parent.height; radius: 4; color: Kirigami.Theme.highlightColor }
                    PC.Label {
                        anchors.centerIn: parent
                        text: parent.index < 7 ? Qt.locale().dayName((parent.index + root.first) % 7, Locale.ShortFormat) : parent.day > 0 ? parent.day : ""
                        font.bold: parent.today || parent.index < 7
                        opacity: parent.index < 7 ? 0.75 : 1
                        color: parent.today ? Kirigami.Theme.highlightedTextColor : Kirigami.Theme.textColor
                    }
                }
            }
        }
    }
}
