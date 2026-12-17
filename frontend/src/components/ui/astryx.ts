import { computed, defineAsyncComponent } from 'vue'
import { themeState } from '../../theme'

// The scoped Neutral stylesheet needs @scope. Older WebViews keep the
// same shell and use the native controls so search always stays usable.
export const useAstryxControls = computed(() =>
  themeState.design === 'astryx' && typeof CSSScopeRule !== 'undefined',
)
export const AstryxControl = defineAsyncComponent(() => import('./AstryxControl.vue'))
