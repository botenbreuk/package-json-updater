import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import App
import "../controls"

ColumnLayout {
    id: actionBar

    property string mode: "patch_minor"
    readonly property string modeLabel: mode === "patch" ? qsTr("Patch")
                                      : mode === "patch_minor" ? qsTr("Patch / Minor")
                                      : qsTr("All incl. Major")

    signal npmInstallRequested()

    spacing: 8

    Rectangle {
        Layout.fillWidth: true
        implicitHeight: 1
        color: Theme.border
    }

    RowLayout {
        Layout.fillWidth: true
        spacing: 8

        SplitButton {
            variant: "primary"
            text: qsTr("Update Selected  ·  %1").arg(actionBar.modeLabel)
            enabledMain: !Project.isFetching && Project.selectedCount > 0
            onMainClicked: Project.updateSelected(actionBar.mode)
            onArrowClicked: modeMenu.popup()
        }

        SplitButton {
            variant: "purple"
            text: qsTr("Update All  ·  %1").arg(actionBar.modeLabel)
            enabledMain: Project.canUpdateAll
            onMainClicked: Project.requestUpdateAll(actionBar.mode)
            onArrowClicked: modeMenu.popup()
        }

        Item { Layout.fillWidth: true }

        // While a check runs: what it is doing and how far it got, above the bar.
        // A fixed preferred width, so the names passing by don't resize it.
        ColumnLayout {
            visible: Project.isFetching
            Layout.fillWidth: true
            Layout.preferredWidth: 380
            Layout.maximumWidth: 380
            Layout.minimumWidth: 140
            spacing: 6

            RowLayout {
                Layout.fillWidth: true
                spacing: 12

                Text {
                    id: activityText
                    Layout.fillWidth: true
                    Layout.minimumWidth: 0
                    text: Project.fetchActivity
                    font.pixelSize: 13
                    color: Project.fetchWaiting ? Theme.warn : Theme.textMuted
                    // A back-off message ends in when it retries: keep that end in view.
                    elide: Project.fetchWaiting ? Text.ElideMiddle : Text.ElideRight

                    HoverHandler { id: activityHover }
                    AppToolTip {
                        visible: activityHover.hovered && activityText.truncated
                        delay: 400
                        text: activityText.text
                    }
                }

                Text {
                    text: qsTr("%1 / %2").arg(Project.fetchCompleted).arg(Project.fetchTotal)
                    font.pixelSize: 13
                    font.bold: true
                    font.features: ({ "tnum": 1 })  // tabular digits: the width doesn't jump as they change
                    color: Theme.textBody
                }
            }

            ProgressBar {
                id: progress
                Layout.fillWidth: true
                Layout.preferredHeight: 6
                from: 0
                to: 1
                value: Project.fetchProgress

                background: Rectangle { radius: 3; color: Theme.surfaceMuted }
                contentItem: Item {
                    Rectangle {
                        width: progress.visualPosition * parent.width
                        height: parent.height
                        radius: 3
                        color: Project.fetchWaiting ? Theme.warn : Theme.accent
                    }
                }
            }
        }

        AppButton {
            variant: "secondary"
            text: qsTr("📦  %1").arg(Pm.installCommand)
            enabled: Project.hasFile
            Layout.preferredHeight: 46
            onClicked: actionBar.npmInstallRequested()
        }
    }

    AppMenu {
        id: modeMenu
        AppMenuItem { text: qsTr("Patch only"); onTriggered: actionBar.mode = "patch" }
        AppMenuItem { text: qsTr("Patch / Minor only"); onTriggered: actionBar.mode = "patch_minor" }
        AppMenuItem { text: qsTr("All (including Major)"); onTriggered: actionBar.mode = "all" }
    }
}
