import React from 'react';
import {Platform} from 'react-native';
import {SafeAreaInsetsContext, SafeAreaProvider} from 'react-native-safe-area-context';
import {RootNavigator} from './navigation/RootNavigator';
import {AppProvider, AppState, useApp} from './state/AppContext';
import {SimulatedMatch} from './simulator/SimulatedMatch';
import {AskProvider} from './ui/Ask';
import {CrashBoundary} from './ui/CrashScreen';
import {ThemeProvider} from './ui/theme';
import {ToastProvider} from './ui/Toast';

function Themed({children}: {children: React.ReactNode}): React.JSX.Element {
  const {themePreference, setThemePreference} = useApp();
  return <ThemeProvider initial={themePreference} onChange={setThemePreference}>{children}</ThemeProvider>;
}

/** On the two-phone page the "phone" has rounded corners; keep the header and tab bar clear of them. */
function Bezel({children}: {children: React.ReactNode}): React.JSX.Element {
  const page = Platform.OS === 'web' ? (globalThis as {location?: {search: string}}).location : undefined;
  if (!page?.search.includes('held=1')) {
    return <>{children}</>;
  }
  return <SafeAreaInsetsContext.Provider value={{top: 18, bottom: 14, left: 0, right: 0}}>{children}</SafeAreaInsetsContext.Provider>;
}

export default function App({overrides}: {overrides?: Parameters<typeof AppProvider>[0]['overrides']}):
  React.JSX.Element {
  return (
    <SafeAreaProvider>
      <Bezel>
        <CrashBoundary>
          <AppProvider overrides={overrides}>
            <Themed>
              <ToastProvider>
                <AskProvider>
                  <CrashBoundary>
                    <RootNavigator />
                  </CrashBoundary>
                </AskProvider>
                {Platform.OS === 'web' ? <SimulatedMatch /> : null}
              </ToastProvider>
            </Themed>
          </AppProvider>
        </CrashBoundary>
      </Bezel>
    </SafeAreaProvider>
  );
}

export type {AppState};
