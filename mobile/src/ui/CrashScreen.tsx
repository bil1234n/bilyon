/** If a screen breaks, say so and offer a way back. Money is on the server and in the vault, never only on a screen. */
import React from 'react';
import {Pressable, StyleSheet, Text, useColorScheme, View} from 'react-native';

interface Props {
  children: React.ReactNode;
  /** Called with what went wrong, for a crash reporter once there is one. */
  onCrash?(error: Error): void;
}

export class CrashBoundary extends React.Component<Props, {error: Error | null; tries: number}> {
  override state = {error: null, tries: 0} as {error: Error | null; tries: number};

  static getDerivedStateFromError(error: Error): {error: Error} {
    return {error};
  }

  override componentDidCatch(error: Error): void {
    this.props.onCrash?.(error);
  }

  override render(): React.ReactNode {
    if (this.state.error) {
      return <CrashScreen onRetry={() => this.setState(s => ({error: null, tries: s.tries + 1}))} />;
    }
    // a new key throws the broken screens away and starts them over
    return <React.Fragment key={this.state.tries}>{this.props.children}</React.Fragment>;
  }
}

/** Uses nothing from the rest of the app, because the rest of the app may be what broke. */
function CrashScreen({onRetry}: {onRetry(): void}): React.JSX.Element {
  const dark = useColorScheme() === 'dark';
  const ink = dark ? '#EAF3EE' : '#10271E';
  return (
    <View style={[styles.page, {backgroundColor: dark ? '#0A1F17' : '#FFFFFF'}]} accessibilityRole="alert">
      <Text style={[styles.title, {color: ink}]}>This screen stopped working</Text>
      <Text style={[styles.body, {color: dark ? '#A9BDB3' : '#54685E'}]}>
        Your money is safe. If you were paying, look at your activity before you pay again.
      </Text>
      <Pressable onPress={onRetry} accessibilityRole="button" accessibilityLabel="Start again" style={styles.button}>
        <Text style={styles.label}>Start again</Text>
      </Pressable>
    </View>
  );
}

const styles = StyleSheet.create({
  page: {flex: 1, justifyContent: 'center', paddingHorizontal: 28, gap: 14},
  title: {fontSize: 28, lineHeight: 34, fontWeight: '700'},
  body: {fontSize: 17, lineHeight: 25},
  button: {marginTop: 18, height: 56, borderRadius: 28, backgroundColor: '#FFCB05', alignItems: 'center', justifyContent: 'center'},
  label: {fontSize: 17, fontWeight: '700', color: '#10271E'},
});
