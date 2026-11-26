/** 小竞同学 model setup copy, with English used by other interface languages. */

/** English guide strings shared by the typed locale dictionaries. */
export const jingworkSetupEn = {
  jingworkWelcomeTitle: 'Welcome to 小竞同学',
  jingworkWelcomeDescription: 'Choose a model to start working with your local tools and skills.',
  jingworkGetStarted: 'Get started',
  jingworkModelsTitle: 'Set up your model',
  jingworkModelsDescription: 'Open model settings to connect a provider or a compatible company model API.',
  jingworkProviderStep: 'Choose a model provider or add a custom model API.',
  jingworkConnectionStep: 'Enter the provider’s API address and any required API key.',
  jingworkSelectionStep: 'Save the provider, then choose a model in the chat.',
  jingworkConfigureModels: 'Configure models',
  jingworkModelsReady: 'A model configuration is ready.',
  jingworkModelsError: 'Could not check your model configuration. Try again.',
  jingworkSettingsError: 'Could not load setup progress. Try again.',
  jingworkSaveError: 'Could not save setup progress. Try again.',
  jingworkRetrySave: 'Retry saving',
  jingworkCheckingModels: 'Checking model configuration',
  jingworkStart: 'Start using 小竞同学',
  jingworkLater: 'Set up later',
  jingworkBack: 'Back',
}

/** Chinese guide strings with the English dictionary's complete key set. */
export const jingworkSetupZh: Record<keyof typeof jingworkSetupEn, string> = {
  jingworkWelcomeTitle: '欢迎使用 小竞同学',
  jingworkWelcomeDescription: '连接模型，开始使用本地工具和技能处理工作任务',
  jingworkGetStarted: '开始设置',
  jingworkModelsTitle: '设置你的模型',
  jingworkModelsDescription: '打开模型设置，连接模型提供商或公司提供的兼容接口',
  jingworkProviderStep: '选择模型提供商，或添加自定义模型 API',
  jingworkConnectionStep: '按服务要求填写 API 地址和 API 密钥',
  jingworkSelectionStep: '保存提供商，然后在对话中选择模型',
  jingworkConfigureModels: '配置模型',
  jingworkModelsReady: '模型配置已就绪',
  jingworkModelsError: '无法检查模型配置，请重试',
  jingworkSettingsError: '无法读取设置进度，请重试',
  jingworkSaveError: '无法保存设置进度，请重试',
  jingworkRetrySave: '重新保存',
  jingworkCheckingModels: '正在检查模型配置',
  jingworkStart: '开始使用 小竞同学',
  jingworkLater: '稍后配置',
  jingworkBack: '返回',
}

/** English fallback copy for the ja interface. */
export const jingworkSetupJa = { ...jingworkSetupEn }

/** English fallback copy for the es interface. */
export const jingworkSetupEs = { ...jingworkSetupEn }

/** English fallback copy for the fr interface. */
export const jingworkSetupFr = { ...jingworkSetupEn }

/** English fallback copy for the de interface. */
export const jingworkSetupDe = { ...jingworkSetupEn }

/** English fallback copy for the ru interface. */
export const jingworkSetupRu = { ...jingworkSetupEn }

/** English fallback copy for the pt interface. */
export const jingworkSetupPt = { ...jingworkSetupEn }
